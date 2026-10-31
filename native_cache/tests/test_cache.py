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
from cache_runtime import CONTEXT, DEFAULTS, create_cache, install_search_cache, load_config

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
                return jsonify(results=[])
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


if __name__ == "__main__":
    unittest.main()
