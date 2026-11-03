# Copyright (c) 2026 佐々木隆志 (Takashi Sasaki) <takashi316@gmail.com> (https://x.com/TakashiSasaki)
"""Offline checks for public, read-only statistics and native-cache compatibility."""

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask, jsonify
from cache_runtime import DEFAULTS, create_cache, install_search_cache
from cache_stats import install_cache_statistics, read_cache_statistics


class CacheStatisticsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "cache.sqlite"
        self.writer = sqlite3.connect(self.path)
        self.addCleanup(self.writer.close)
        self.writer.execute("PRAGMA journal_mode=WAL")
        self.writer.execute("CREATE TABLE properties (name TEXT, value TEXT, m_time INTEGER)")
        self.writer.execute("INSERT INTO properties VALUES ('private-metadata', 'private secret', 1)")
        for name in ["search_responses", "eng_demo", "eng_empty", 'future"context']:
            self.writer.execute('CREATE TABLE "' + name.replace('"', '""') + '" (key TEXT, value BLOB, expire INTEGER)')
        self.writer.commit()

    def insert(self, table, key, value, expiry):
        quoted = '"' + table.replace('"', '""') + '"'
        self.writer.execute(f"INSERT INTO {quoted} VALUES (?, ?, ?)", (key, value, expiry))
        self.writer.commit()

    def test_counts_expiry_serialized_bytes_and_wal_without_loading_or_changing_values(self):
        rows = [
            ("search_responses", "private query key", "検索語とURL: secret.example".encode(), 2000),
            ("search_responses", "private-old", b"not-a-valid-serialized-value", 999),
            ("eng_demo", "private-engine-key", b"bootstrap", 1000),
            ("eng_demo", "invalid-expiry", b"bad", None),
            ('future"context', "private-future-key", b"future", 2000),
        ]
        for row in rows:
            self.insert(*row)
        def digests():
            return [hashlib.sha256(Path(str(self.path) + suffix).read_bytes()).hexdigest() for suffix in ["", "-wal"]]
        before = digests()
        with patch("cache_stats.time.time", return_value=1000):
            data = read_cache_statistics(self.path)
        self.assertEqual(data["summary"], {
            "entries": 5, "unexpired_entries": 3, "expired_entries": 1,
            "permanent_entries": 0, "invalid_expiry_entries": 1, "value_bytes": sum(len(row[2]) for row in rows),
        })
        groups = {group["kind"]: group for group in data["groups"]}
        self.assertEqual(groups["search_responses"]["entries"], 2)
        self.assertEqual(groups["engine_state"]["tables"], 2)
        self.assertEqual(groups["other"]["entries"], 1)
        self.assertTrue(all(file["exists"] for file in data["files"]))
        self.assertEqual(data["total_file_bytes"], sum(file["bytes"] for file in data["files"]))
        self.assertGreater(data["total_file_bytes"], self.path.stat().st_size)
        self.assertEqual(digests(), before)
        serialized = json.dumps(data, ensure_ascii=False)
        for private in [self.directory.name, "private", "secret.example", "検索語", 'future"context']:
            self.assertNotIn(private, serialized)
        self.insert("search_responses", "new-query", b"new", 2000)
        self.assertEqual(read_cache_statistics(self.path)["summary"]["entries"], 6)

    def test_empty_cache_and_missing_sidecars(self):
        self.writer.execute("PRAGMA journal_mode=DELETE")
        self.writer.close()
        data = read_cache_statistics(self.path)
        self.assertEqual(data["summary"]["entries"], 0)
        self.assertEqual(data["summary"]["value_bytes"], 0)
        self.assertTrue(all(not file["exists"] for file in data["files"] if file["role"] != "database"))

    def test_null_search_expiry_is_permanent_and_null_engine_expiry_is_invalid(self):
        self.insert("search_responses", "query", b"saved-response", None)
        self.insert("eng_demo", "bootstrap", b"invalid-expiry", None)
        data = read_cache_statistics(self.path)
        self.assertEqual(data["summary"]["entries"], 2)
        self.assertEqual(data["summary"]["permanent_entries"], 1)
        self.assertEqual(data["summary"]["unexpired_entries"], 1)
        self.assertEqual(data["summary"]["expired_entries"], 0)
        self.assertEqual(data["summary"]["invalid_expiry_entries"], 1)

    def test_missing_or_unsupported_databases_fail_without_creating_a_file(self):
        missing = self.path.with_name("missing.sqlite")
        with self.assertRaises(sqlite3.Error):
            read_cache_statistics(missing)
        self.assertFalse(missing.exists())
        self.writer.execute("DROP TABLE search_responses")
        self.writer.commit()
        with self.assertRaises(sqlite3.DatabaseError):
            read_cache_statistics(self.path)

    def test_http_freshness_headers_privacy_head_and_generic_failure(self):
        app = Flask(__name__)
        install_cache_statistics(app, self.path, {**DEFAULTS, "directory": self.directory.name, "private": "secret"})
        with app.test_client() as client:
            first = client.get("/api/cache-stats")
            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.get_json()["summary"]["entries"], 0)
            self.insert("search_responses", "private-key", b"private-payload", 2000)
            response = client.get("/api/cache-stats?check=fresh")
            self.assertEqual(response.get_json()["summary"]["entries"], 1)
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertNotIn("private", response.get_data(as_text=True))
            self.assertNotIn(self.directory.name, response.get_data(as_text=True))
            head = client.head("/api/cache-stats")
            self.assertEqual(head.status_code, 200)
            self.assertEqual(head.data, b"")
            post = client.post("/api/cache-stats")
            self.assertEqual(post.status_code, 405)
            self.assertIn("no-store", post.headers["Cache-Control"])
            self.writer.execute("DROP TABLE search_responses")
            self.writer.commit()
            failed = client.get("/api/cache-stats")
            self.assertEqual(failed.status_code, 503)
            self.assertEqual(failed.get_json(), {"error": "Cache statistics are temporarily unavailable"})
            self.assertIn("no-store", failed.headers["Cache-Control"])


class NativeStatisticsIntegrationTests(unittest.TestCase):
    def test_statistics_share_native_cache_without_searches_or_expiry_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            config = {**DEFAULTS, "directory": directory}
            cache = create_cache(config)
            cache.set("private-query-key", {"payload": {"results": []}}, expire=600, ctx="search_responses")
            cache.set("bootstrap", "engine-state", expire=600, ctx="eng_demo")
            with cache.DB:
                cache.DB.execute("UPDATE search_responses SET expire = 1")
            app = Flask(__name__)
            searches = []

            @app.get("/search")
            def search():
                searches.append(True)
                return jsonify(results=[{"title": "example"}])

            install_search_cache(app, cache, config)
            install_cache_statistics(app, cache.db_url, config)
            with app.test_client() as client:
                first = client.get("/api/cache-stats").get_json()
                self.assertEqual(first["summary"]["entries"], 2)
                self.assertEqual(first["summary"]["expired_entries"], 1)
                self.assertEqual(cache.DB.execute("SELECT COUNT(*) FROM search_responses").fetchone()[0], 1)
                self.assertEqual(searches, [])
                result = client.get("/search?q=integration&format=json")
                self.assertEqual(result.get_json()["_cache"]["status"], "MISS")
                hit = client.get("/search?q=integration&format=json")
                self.assertEqual(hit.get_json()["_cache"]["status"], "HIT")
                self.assertEqual(len(searches), 1)


if __name__ == "__main__":
    unittest.main()
