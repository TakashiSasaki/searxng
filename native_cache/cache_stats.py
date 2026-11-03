# Copyright (c) 2026 佐々木隆志 (Takashi Sasaki) <takashi316@gmail.com> (https://x.com/TakashiSasaki)
"""Read aggregate cache statistics without loading values or running maintenance."""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

FIELDS = ("entries", "unexpired_entries", "expired_entries", "permanent_entries", "invalid_expiry_entries", "value_bytes")
POLICY_FIELDS = (
    "enabled", "search_ttl_seconds", "news_ttl_seconds", "weather_ttl_seconds",
    "empty_ttl_seconds", "engine_default_ttl_seconds", "maintenance_seconds", "retain_expired_entries",
)


def read_cache_statistics(path: str | Path) -> dict:
    path = Path(path).absolute()
    now = time.time()
    groups = {kind: {"kind": kind, "tables": 0, **dict.fromkeys(FIELDS, 0)}
              for kind in ("search_responses", "engine_state", "other")}
    # A separate read-only connection avoids native get()/state() maintenance
    # and deserialization, which could reveal query text or mutate the cache.
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        if "properties" not in tables or "search_responses" not in tables:
            raise sqlite3.DatabaseError("Unsupported cache schema")
        for table in tables:
            if table == "properties":
                continue
            quoted = '"' + table.replace('"', '""') + '"'
            permanent = "expire IS NULL" if table == "search_responses" else "0"
            row = connection.execute(f"""
                SELECT COUNT(*),
                    COALESCE(SUM(CASE WHEN ({permanent}) OR (typeof(expire) = 'integer' AND expire >= ?) THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN typeof(expire) = 'integer' AND expire < ? THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN {permanent} THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN NOT ({permanent}) AND typeof(expire) != 'integer' THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(LENGTH(CAST(value AS BLOB))), 0)
                FROM {quoted}
            """, (now, now)).fetchone()
            kind = "search_responses" if table == "search_responses" else (
                "engine_state" if table.startswith("eng_") else "other"
            )
            group = groups[kind]
            group["tables"] += 1
            for field, value in zip(FIELDS, row):
                group[field] += value
        files = []
        for role, suffix in (("database", ""), ("wal", "-wal"), ("shm", "-shm")):
            file = Path(str(path) + suffix)
            try:
                size = file.stat().st_size
                exists = True
            except FileNotFoundError:
                if not suffix:
                    raise
                size, exists = 0, False
            files.append({"role": role, "name": file.name, "exists": exists, "bytes": size})
        return {
            "observed_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
            "summary": {field: sum(group[field] for group in groups.values()) for field in FIELDS},
            "groups": [group for group in groups.values() if group["tables"]],
            "files": files,
            "total_file_bytes": sum(file["bytes"] for file in files),
        }
    finally:
        connection.close()


def install_cache_statistics(app, path: str | Path, config: dict) -> None:
    from flask import request

    policy = {key: config[key] for key in POLICY_FIELDS}

    @app.route("/api/cache-stats", methods=["GET"], provide_automatic_options=False)
    def cache_statistics():
        try:
            data = read_cache_statistics(path)
        except (OSError, sqlite3.Error, ValueError):
            return app.json.response({"error": "Cache statistics are temporarily unavailable"}), 503
        return app.json.response({**data, "policy": policy})

    @app.after_request
    def uncached_statistics(response):
        if request.path == "/api/cache-stats":
            response.headers["Cache-Control"] = "no-store, max-age=0"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response
