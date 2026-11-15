# Copyright (c) 2026 佐々木隆志 (Takashi Sasaki) <takashi316@gmail.com> (https://x.com/TakashiSasaki)
"""Exercise applied language through the pinned SearXNG route and cache."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class SearchMetadataTests(unittest.TestCase):
    def test_search_json_records_resolved_language_on_miss_and_hit(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory, "cache.yml")
            config.write_text(f"directory: {directory}\n")
            from searx import settings

            with (
                patch.dict(os.environ, {"SEARXNG_CACHE_CONFIG": str(config)}),
                patch.dict(settings["server"], {"secret_key": "search-metadata-test"}),
                patch.dict(settings["search"], {"formats": ["html", "json"]}),
            ):
                from cached_app import app

                with app.test_client() as client:
                    for query, language in [("random uuid", "all"), (":fr random uuid", "fr")]:
                        params = {"q": query, "language": "all", "format": "json"}
                        first = client.get("/search", query_string=params).get_json()
                        self.assertEqual(first["language_applied"], language)
                        self.assertEqual(first["_cache"]["status"], "MISS")
                        self.assertEqual(first["results"], [])
                        self.assertEqual(len(first["answers"]), 1)
                        saved = client.get("/search", query_string=params).get_json()
                        self.assertEqual(saved["language_applied"], language)
                        self.assertEqual(saved["_cache"]["status"], "HIT")
                        self.assertEqual(saved["_cache"]["fetched_at"], first["_cache"]["fetched_at"])
