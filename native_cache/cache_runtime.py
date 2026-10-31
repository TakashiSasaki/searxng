"""Reuse SearXNG's SQLite cache for engine state and complete JSON searches."""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml
from flask import Response, g, request
from searx.cache import ExpireCacheCfg, ExpireCacheSQLite

LOG = logging.getLogger("searx.search_cache")
CONTEXT = "search_responses"
DEFAULTS = {
    "enabled": True,
    "directory": "/var/cache/searxng/persistent-cache",
    "search_ttl_seconds": 86400,
    "news_ttl_seconds": 900,
    "weather_ttl_seconds": 300,
    "empty_ttl_seconds": 60,
    "engine_default_ttl_seconds": 604800,
    "maintenance_seconds": 300,
}


def load_config(path: str | None = None) -> dict:
    path = path or os.environ.get("SEARXNG_CACHE_CONFIG", "/etc/searxng/cache.yml")
    config = dict(DEFAULTS)
    source = Path(path)
    if source.exists():
        supplied = yaml.safe_load(source.read_text()) or {}
        if not isinstance(supplied, dict) or set(supplied) - set(DEFAULTS):
            raise ValueError("cache.yml contains invalid or unknown settings")
        config.update(supplied)
    if not isinstance(config["enabled"], bool):
        raise ValueError("cache enabled must be true or false")
    for name in DEFAULTS:
        if name.endswith("_seconds"):
            value = config[name]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
    if config["engine_default_ttl_seconds"] < 1 or config["maintenance_seconds"] < 1:
        raise ValueError("engine default TTL and maintenance interval must be positive")
    if not isinstance(config["directory"], str) or not Path(config["directory"]).is_absolute():
        raise ValueError("cache directory must be an absolute path")
    return config


def create_cache(config: dict) -> ExpireCacheSQLite:
    directory = Path(config["directory"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    cache = ExpireCacheSQLite(ExpireCacheCfg(
        name="ENGINES_CACHE",
        db_url=str(directory / "cache.sqlite"),
        MAXHOLD_TIME=config["engine_default_ttl_seconds"],
        MAINTENANCE_PERIOD=config["maintenance_seconds"],
        # Preserve the installed upstream engine-cache per-item limit.
        MAX_VALUE_LEN=1024 * 1024 * 1024,
    ))
    # Initialize before engine startup threads begin using this database.
    cache.create_table(CONTEXT)
    Path(cache.db_url).chmod(0o600)
    return cache


def request_ttl(config: dict, engine_categories: dict[str, list[str]]) -> int:
    ttl = config["search_ttl_seconds"]
    categories = set(request.args.get("categories", "general").split(","))
    for engine in request.args.get("engines", "").split(","):
        categories.update(engine_categories.get(engine.strip(), []))
    if categories & {"weather", "currency"}:
        ttl = min(ttl, config["weather_ttl_seconds"])
    if "news" in categories or request.args.get("time_range") == "day":
        ttl = min(ttl, config["news_ttl_seconds"])
    return ttl


def install_search_cache(app, cache: ExpireCacheSQLite, config: dict,
                         engine_categories: dict[str, list[str]] | None = None,
                         settings_tag: str = "") -> None:
    engine_categories = engine_categories or {}
    locks = Path(config["directory"]) / "locks"
    locks.mkdir(mode=0o700, exist_ok=True)

    def annotate(payload: dict, status: str, fetched_at: float, ttl: int) -> Response:
        data = dict(payload)
        age = max(0, time.time() - fetched_at)
        data["_cache"] = {
            "status": status,
            "fetched_at": datetime.fromtimestamp(fetched_at, timezone.utc).isoformat(),
            "age_seconds": round(age, 3),
            "ttl_seconds": ttl,
        }
        response = app.json.response(data)
        response.headers["X-SearXNG-Cache"] = status
        response.headers["Age"] = str(int(age))
        response.headers["Cache-Control"] = "no-store"
        return response

    def read_entry(key: str, ttl: int):
        entry = cache.get(key, ctx=CONTEXT)
        if not isinstance(entry, dict) or not isinstance(entry.get("payload"), dict):
            return None
        if time.time() - entry["fetched_at"] >= min(ttl, entry["ttl"]):
            return None
        return entry

    @app.before_request
    def cached_search():
        g.search_cache_pending = False
        g.search_cache_lock = None
        g.search_cache_bypass = False
        if request.method != "GET" or request.path not in {"/", "/search"} or request.args.get("format") != "json":
            return None
        ttl = request_ttl(config, engine_categories)
        controls = request.headers.get("Cache-Control", "").lower()
        if (not config["enabled"] or not ttl or request.cookies
                or request.headers.get("Authorization") or "no-store" in controls):
            g.search_cache_bypass = True
            return None
        if not request.args.get("q", "").strip():
            return None
        parameters = []
        for name in sorted(request.args):
            values = request.args.getlist(name)
            if name in {"categories", "engines"}:
                values = [",".join(sorted(set(v.strip() for v in value.split(",")))) for value in values]
            elif name == "q":
                values = [value.strip() for value in values]
            parameters.append((name, values))
        key = cache.secret_hash(json.dumps(
            ["json-search-v1", settings_tag, parameters, request.headers.get("Accept-Language", "")],
            ensure_ascii=False, separators=(",", ":"),
        ))
        refresh = "no-cache" in controls or "max-age=0" in controls
        try:
            if not refresh:
                entry = read_entry(key, ttl)
                if entry:
                    return annotate(entry["payload"], "HIT", entry["fetched_at"], entry["ttl"])
            # Fixed lock stripes coalesce concurrent requests across processes.
            # Engine-cache DB operations do not hold this request lock.
            descriptor = os.open(locks / (key[:2] + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
            g.search_cache_lock = descriptor
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            if not refresh:
                entry = read_entry(key, ttl)
                if entry:
                    return annotate(entry["payload"], "HIT", entry["fetched_at"], entry["ttl"])
            g.search_cache_key = key
            g.search_cache_ttl = ttl
            g.search_cache_refresh = refresh
            g.search_cache_pending = True
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            LOG.warning("Search cache read failed (%s); searching normally", type(exc).__name__)
            g.search_cache_bypass = True
        return None

    @app.after_request
    def save_search(response):
        if not getattr(g, "search_cache_pending", False):
            if getattr(g, "search_cache_bypass", False) and response.is_json:
                response.headers["X-SearXNG-Cache"] = "BYPASS"
            return response
        if response.status_code != 200 or not response.is_json or response.is_streamed:
            return response
        payload = response.get_json(silent=True)
        if not isinstance(payload, dict) or payload.get("error") or not isinstance(payload.get("results"), list):
            return response
        positive = any(payload.get(name) for name in ("results", "answers", "infoboxes"))
        if not positive and payload.get("unresponsive_engines"):
            return response
        ttl = g.search_cache_ttl if positive else min(g.search_cache_ttl, config["empty_ttl_seconds"])
        fetched_at = time.time()
        status = "REFRESH" if g.search_cache_refresh else "MISS"
        if ttl:
            try:
                saved = cache.set(g.search_cache_key, {
                    "payload": payload, "fetched_at": fetched_at, "ttl": ttl,
                }, expire=ttl, ctx=CONTEXT)
                if not saved:
                    status = "BYPASS"
            except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
                LOG.warning("Search cache write failed (%s); returning live results", type(exc).__name__)
                status = "BYPASS"
        else:
            status = "BYPASS"
        return annotate(payload, status, fetched_at, ttl)

    @app.teardown_request
    def release_search_lock(_exc):
        descriptor = getattr(g, "search_cache_lock", None)
        if descriptor is not None:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)
            g.search_cache_lock = None
