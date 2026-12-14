# Copyright (c) 2026 佐々木隆志 (Takashi Sasaki) <takashi316@gmail.com> (https://x.com/TakashiSasaki)
"""Test native SearXNG SQLite persistence and Flask JSON response caching."""

import concurrent.futures
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask, jsonify, request
from cache_runtime import CONTEXT, DEFAULTS, QUERY_TTLS, create_cache, install_search_cache, load_config

ROW = {"title": "Example", "url": "https://example.org", "content": "result", "engine": "test"}


class NativeCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config = {**DEFAULTS, "directory": self.directory.name}
        self.cache = create_cache(self.config)
        self.calls = 0
        self.call_lock = threading.Lock()
        self.app = self.make_app()

    def make_app(self, cache=None, config=None, tag="profile-one"):
        app = Flask(__name__)

        @app.get("/search")
        def search():
            with self.call_lock:
                self.calls += 1
            query = request.args.get("q")
            if query == "slow":
                time.sleep(0.08)
            if query == "http-error":
                return jsonify(error="unavailable"), 503
            if query == "engines-failed":
                return jsonify(results=[], unresponsive_engines=[["test", "timeout"]])
            if query == "empty":
                return jsonify(results=[], unresponsive_engines=[])
            return jsonify(results=[ROW] * 7)

        install_search_cache(app, cache or self.cache, config or self.config,
                             {"news-engine": ["news"], "weather-engine": ["weather"]}, tag)
        return app

    def get(self, query="same", headers=None, app=None, **params):
        with (app or self.app).test_client() as client:
            return client.get("/search", query_string={"q": query, "format": "json", **params}, headers=headers)

    def test_second_query_hits_native_cache_and_keeps_full_results(self):
        first = self.get().get_json()
        second = self.get().get_json()
        self.assertEqual(self.calls, 1)
        self.assertEqual(first["_cache"]["status"], "MISS")
        self.assertEqual(second["_cache"]["status"], "HIT")
        self.assertEqual(first["_cache"]["fetched_at"], second["_cache"]["fetched_at"])
        self.assertEqual(len(second["results"]), 7)
        self.assertEqual(self.cache.DB.execute(f"SELECT COUNT(*) FROM {CONTEXT}").fetchone()[0], 1)

    def test_language_category_engine_filters_and_profiles_are_isolated(self):
        for params in [{}, {"language": "ja-JP"}, {"language": "all"}, {"categories": "news"},
                       {"engines": "a"}, {"time_range": "day"}, {"safesearch": "2"}]:
            self.get(**params)
            self.get(**params)
        self.assertEqual(self.calls, 7)
        self.get(app=self.make_app(tag="profile-two"))
        self.assertEqual(self.calls, 8)

    def test_engine_order_is_reusable_but_query_case_is_preserved(self):
        self.get(engines="b,a")
        self.assertEqual(self.get(engines="a,b").get_json()["_cache"]["status"], "HIT")
        self.get(query="Same", engines="a,b")
        self.assertEqual(self.calls, 2)

    def test_persists_across_new_cache_and_application_instances(self):
        self.get()
        new_cache = create_cache(self.config)
        response = self.get(app=self.make_app(cache=new_cache))
        self.assertEqual(response.get_json()["_cache"]["status"], "HIT")
        self.assertEqual(self.calls, 1)

    def test_previous_settings_remain_readable_and_refresh_uses_current_key(self):
        old_tag = "a" * 64
        oldest = self.get(app=self.make_app(tag=old_tag)).get_json()["_cache"]
        app = self.make_app(config={**self.config, "previous_settings_tags": [old_tag]}, tag="current")
        inherited = self.get(app=app).get_json()["_cache"]
        self.assertEqual(inherited["status"], "HIT")
        self.assertEqual(inherited["fetched_at"], oldest["fetched_at"])
        self.assertEqual(self.calls, 1)
        refreshed = self.get(app=app, headers={"Cache-Control": "no-cache"}).get_json()["_cache"]
        self.assertEqual(refreshed["status"], "REFRESH")
        self.assertEqual(self.get(app=app).get_json()["_cache"]["fetched_at"], refreshed["fetched_at"])
        self.assertEqual(self.cache.DB.execute(f"SELECT COUNT(*) FROM {CONTEXT}").fetchone()[0], 2)

    def test_expiration_uses_upstream_sqlite_expiry(self):
        self.get()
        with self.cache.DB:
            self.cache.DB.execute(f"UPDATE {CONTEXT} SET expire = 1")
        self.assertEqual(self.get().get_json()["_cache"]["status"], "MISS")
        self.assertEqual(self.calls, 2)

    def test_lowered_ttl_invalidates_an_older_entry(self):
        self.get()
        row = self.cache.DB.execute(f"SELECT key FROM {CONTEXT}").fetchone()
        entry = self.cache.get(row[0], ctx=CONTEXT)
        entry["fetched_at"] -= 100
        self.cache.set(row[0], entry, expire=1000, ctx=CONTEXT)
        app = self.make_app(config={**self.config, "search_ttl_seconds": 1})
        self.assertEqual(self.get(app=app).get_json()["_cache"]["status"], "MISS")
        self.assertEqual(self.calls, 2)

    def test_ttl_zero_disables_query_caching(self):
        app = self.make_app(config={**self.config, "search_ttl_seconds": 0})
        self.get(app=app)
        self.get(app=app)
        self.assertEqual(self.calls, 2)
        self.assertEqual(self.cache.DB.execute(f"SELECT COUNT(*) FROM {CONTEXT}").fetchone()[0], 0)

    def test_refresh_bypasses_a_hit_and_replaces_it(self):
        self.get()
        refreshed = self.get(headers={"Cache-Control": "no-cache"})
        self.assertEqual(refreshed.get_json()["_cache"]["status"], "REFRESH")
        self.assertEqual(self.get().get_json()["_cache"]["status"], "HIT")
        self.assertEqual(self.calls, 2)

    def test_no_store_and_cookies_bypass_shared_cache(self):
        self.get(headers={"Cache-Control": "no-store"})
        self.get(headers={"Cache-Control": "no-store"})
        with self.app.test_client() as client:
            client.set_cookie("preferences", "private")
            client.get("/search?q=same&format=json")
        self.assertEqual(self.calls, 3)
        self.assertEqual(self.cache.DB.execute(f"SELECT COUNT(*) FROM {CONTEXT}").fetchone()[0], 0)

    def test_http_and_engine_errors_are_not_cached(self):
        for query in ["http-error", "engines-failed"]:
            self.get(query)
            self.get(query)
        self.assertEqual(self.calls, 4)
        self.assertEqual(self.cache.DB.execute(f"SELECT COUNT(*) FROM {CONTEXT}").fetchone()[0], 0)

    def test_empty_results_have_shorter_ttl(self):
        self.get("empty")
        result = self.get("empty").get_json()
        self.assertEqual(self.calls, 1)
        self.assertEqual(result["_cache"]["ttl_seconds"], 60)

    def test_legacy_empty_response_requires_a_verified_refresh(self):
        _, cache, app = self.permanent_app()
        self.get("empty", app=app)
        key = cache.DB.execute(f"SELECT key FROM {CONTEXT}").fetchone()[0]
        saved = cache.get(key, ctx=CONTEXT)
        saved.pop("empty_response_verified")
        cache.set(key, saved, expire=None, ctx=CONTEXT)

        failures = [["duckduckgo web", "server API error"]]
        with patch.dict(app.view_functions, {
            "search": lambda: jsonify(results=[], unresponsive_engines=failures),
        }):
            failed = self.get("empty", app=app).get_json()
        self.assertEqual(failed["unresponsive_engines"], failures)
        self.assertNotIn("_cache", failed)
        self.assertEqual(cache.get(key, ctx=CONTEXT), saved)

        verified = self.get("empty", app=app).get_json()
        self.assertEqual(verified["_cache"]["status"], "MISS")
        self.assertEqual(self.get("empty", app=app).get_json()["_cache"]["status"], "HIT")
        self.assertIsNone(verified["_cache"]["ttl_seconds"])

    def test_news_and_weather_ttls(self):
        self.assertEqual(self.get(engines="news-engine").get_json()["_cache"]["ttl_seconds"], 900)
        self.assertEqual(self.get(engines="weather-engine").get_json()["_cache"]["ttl_seconds"], 300)

    def test_concurrent_identical_queries_are_coalesced(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            statuses = list(executor.map(lambda _: self.get("slow").get_json()["_cache"]["status"], range(5)))
        self.assertEqual(self.calls, 1)
        self.assertEqual(statuses.count("MISS"), 1)
        self.assertEqual(statuses.count("HIT"), 4)

    def test_cache_failure_does_not_break_live_search(self):
        with patch.object(self.cache, "get", side_effect=sqlite3.OperationalError("unavailable")):
            response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-SearXNG-Cache"], "BYPASS")
        self.assertEqual(self.calls, 1)

    def test_existing_engine_cache_values_share_persistent_storage(self):
        self.cache.set("bootstrap", "native-value", expire=600, ctx="eng_demo")
        new_cache = create_cache(self.config)
        self.assertEqual(new_cache.get("bootstrap", ctx="eng_demo"), "native-value")

    def test_invalid_configuration_is_rejected(self):
        path = Path(self.directory.name) / "config.yml"
        for data in [{"search_ttl_seconds": -1}, {"enabled": "yes"}, {"unknown": 1}, {"directory": "relative"}]:
            path.write_text(json.dumps(data))
            with self.subTest(data=data), self.assertRaises(ValueError):
                load_config(str(path))

    def permanent_app(self):
        config = {**self.config, **dict.fromkeys(QUERY_TTLS, None), "retain_expired_entries": True}
        cache = create_cache(config)
        self.addCleanup(cache.DB.close)
        return config, cache, self.make_app(cache=cache, config=config)

    def test_permanent_response_survives_years_and_a_new_cache_instance(self):
        config, cache, app = self.permanent_app()
        first = self.get(app=app).get_json()
        self.assertIsNone(first["_cache"]["ttl_seconds"])
        self.assertIsNone(cache.DB.execute(f"SELECT expire FROM {CONTEXT}").fetchone()[0])
        with patch("cache_runtime.time.time", return_value=time.time() + 100 * 365 * 86400):
            other = create_cache(config)
            self.addCleanup(other.DB.close)
            result = self.get(app=self.make_app(cache=other, config=config)).get_json()
        self.assertEqual(result["_cache"]["status"], "HIT")
        self.assertEqual(result["_cache"]["fetched_at"], first["_cache"]["fetched_at"])
        self.assertEqual(self.calls, 1)

    def test_adopts_saved_expired_queries_without_rewriting_the_payload(self):
        first = self.get().get_json()
        with self.cache.DB:
            self.cache.DB.execute(f"UPDATE {CONTEXT} SET expire = 1")
        before = self.cache.DB.execute(f"SELECT value FROM {CONTEXT}").fetchone()[0]
        _, cache, app = self.permanent_app()
        result = self.get(app=app).get_json()
        self.assertEqual(result["_cache"]["status"], "HIT")
        self.assertIsNone(result["_cache"]["ttl_seconds"])
        self.assertEqual(result["_cache"]["fetched_at"], first["_cache"]["fetched_at"])
        self.assertEqual(cache.DB.execute(f"SELECT value FROM {CONTEXT}").fetchone()[0], before)
        self.assertEqual(self.calls, 1)

    def test_retains_expired_engine_rows_but_renews_engine_state(self):
        config, cache, _ = self.permanent_app()
        cache.set("bootstrap", "old-engine-state", expire=60, ctx="eng_demo")
        with cache.DB:
            cache.DB.execute("UPDATE eng_demo SET expire = 1")
        self.assertIsNone(cache.get("bootstrap", ctx="eng_demo"))
        cache.maintenance(force=True, truncate=True)
        self.assertEqual(cache.DB.execute("SELECT COUNT(*) FROM eng_demo").fetchone()[0], 1)
        other = create_cache(config)
        self.addCleanup(other.DB.close)
        self.assertEqual(other.DB.execute("SELECT COUNT(*) FROM eng_demo").fetchone()[0], 1)
        other.set("bootstrap", "new-engine-state", expire=60, ctx="eng_demo")
        self.assertEqual(other.get("bootstrap", ctx="eng_demo"), "new-engine-state")

    def test_permanent_news_weather_and_empty_queries_are_cached(self):
        _, _, app = self.permanent_app()
        for query, params in [("general", {}), ("news", {"engines": "news-engine"}),
                              ("weather", {"engines": "weather-engine"}), ("empty", {})]:
            self.get(query, app=app, **params)
            result = self.get(query, app=app, **params).get_json()
            self.assertEqual(result["_cache"]["status"], "HIT")
            self.assertIsNone(result["_cache"]["ttl_seconds"])
        self.assertEqual(self.calls, 4)

    def test_failed_refresh_keeps_a_permanent_response_and_success_updates_it(self):
        _, cache, app = self.permanent_app()
        first = self.get(app=app).get_json()
        with patch.dict(app.view_functions, {"search": lambda: (jsonify(error="unavailable"), 503)}):
            failed = self.get(app=app, headers={"Cache-Control": "no-cache"})
        self.assertEqual(failed.status_code, 503)
        result = self.get(app=app).get_json()
        self.assertEqual(result["_cache"]["status"], "HIT")
        self.assertEqual(result["_cache"]["fetched_at"], first["_cache"]["fetched_at"])
        refreshed = self.get(app=app, headers={"Cache-Control": "no-cache"}).get_json()
        self.assertEqual(refreshed["_cache"]["status"], "REFRESH")
        self.assertIsNone(refreshed["_cache"]["ttl_seconds"])
        self.assertIsNone(cache.DB.execute(f"SELECT expire FROM {CONTEXT}").fetchone()[0])

    def test_concurrent_permanent_queries_are_coalesced(self):
        _, _, app = self.permanent_app()
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            statuses = list(executor.map(lambda _: self.get("slow", app=app).get_json()["_cache"]["status"], range(5)))
        self.assertEqual(statuses.count("MISS"), 1)
        self.assertEqual(statuses.count("HIT"), 4)
        self.assertEqual(self.calls, 1)

    def test_finite_ttl_can_be_restored_for_permanent_records(self):
        config, cache, app = self.permanent_app()
        self.get(app=app)
        finite = self.make_app(cache=cache, config={**config, "search_ttl_seconds": 1})
        with patch("cache_runtime.time.time", return_value=time.time() + 100):
            result = self.get(app=finite).get_json()
        self.assertEqual(result["_cache"]["status"], "MISS")
        self.assertEqual(result["_cache"]["ttl_seconds"], 1)
        self.assertEqual(self.calls, 2)

    def test_nullable_ttls_are_distinct_from_invalid_config_and_disabled_caching(self):
        path = Path(self.directory.name) / "retention.yml"
        path.write_text(json.dumps({**dict.fromkeys(QUERY_TTLS, None), "retain_expired_entries": True}))
        config = load_config(str(path))
        self.assertTrue(config["retain_expired_entries"])
        self.assertTrue(all(config[key] is None for key in QUERY_TTLS))
        for data in [{"engine_default_ttl_seconds": None}, {"maintenance_seconds": None},
                     {"retain_expired_entries": "true"}, {"search_ttl_seconds": False}]:
            path.write_text(json.dumps(data))
            with self.subTest(data=data), self.assertRaises(ValueError):
                load_config(str(path))


if __name__ == "__main__":
    unittest.main()
