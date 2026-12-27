# Copyright (c) 2026 佐々木隆志 (Takashi Sasaki) <takashi316@gmail.com> (https://x.com/TakashiSasaki)
"""Exercise applied language through the pinned SearXNG route and cache."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit


class SearchMetadataTests(unittest.TestCase):
    def test_search_json_language_engine_exclusion_and_duckduckgo_errors(self):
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

                    from searx.search import Search

                    seen_engines = []

                    def record_search(search):
                        seen_engines.append({ref.name for ref in search.search_query.engineref_list})
                        return True

                    with patch.object(Search, "search_standard", record_search):
                        for query, selection in [
                            ("contract check", {"categories": "general"}),
                            ("contract check", {"categories": "web"}),
                            ("!web contract check", {"engines": "duckduckgo"}),
                        ]:
                            params = {"q": query, "format": "json", "language": "all", **selection}
                            default = client.get("/search", query_string=params).get_json()
                            self.assertIn("duckduckgo", seen_engines[-1])
                            excluded = client.get(
                                "/search", query_string={**params, "mcp_exclude_duckduckgo_html": "1"},
                            ).get_json()
                            self.assertEqual(excluded["_cache"]["status"], "MISS")
                            self.assertEqual(seen_engines[-1], seen_engines[-2] - {"duckduckgo"})
                            self.assertEqual(default["_cache"]["status"], "MISS")

                    self.verify_duckduckgo_missing_first_page_link(client)
                    self.verify_loopback_proxy_headers(client)
                    self.verify_duckduckgo_rate_limit_suspension(client)

    def verify_loopback_proxy_headers(self, client):
        with self.assertNoLogs("searx.botdetection", level="ERROR"):
            cfg_resp = client.get("/config", environ_base={"REMOTE_ADDR": "127.0.0.1"})
        self.assertEqual(cfg_resp.status_code, 200)

    def verify_duckduckgo_rate_limit_suspension(self, client):
        import searx.network
        from searx.engines import engines
        from searx.extended_types import SXNG_Response
        from searx.search.processors import PROCESSORS

        def status_response(url, status_code, html=b""):
            reply = SXNG_Response()
            reply.url = url
            reply.status_code = status_code
            reply.content = html
            return reply

        params = {"q": "rate limit check", "engines": "duckduckgo web", "format": "json", "language": "all"}
        engine = engines["duckduckgo web"]
        processor = PROCESSORS["duckduckgo web"]
        html = b'<link id="deep_preload_link" href="https://links.duckduckgo.com/d.js?q=fixture">'
        try:
            processor.suspended_status.resume()
            with (
                patch.object(engine, "get", side_effect=lambda url, **_: status_response(url, 202)),
                patch.object(searx.network, "get") as followup,
            ):
                rate_limited = client.get("/search", query_string=params).get_json()
                self.assertEqual(rate_limited["unresponsive_engines"], [["duckduckgo web", "too many requests"]])
                self.assertTrue(processor.suspended_status.is_suspended)
                followup.assert_not_called()

            processor.suspended_status.resume()
            with (
                patch.object(engine, "get", side_effect=lambda url, **_: status_response(url, 200, html)),
                patch.object(searx.network, "get", side_effect=lambda url, **_: status_response(url, 429)),
            ):
                rate_limited_api = client.get("/search", query_string=params).get_json()
                self.assertEqual(rate_limited_api["unresponsive_engines"], [["duckduckgo web", "too many requests"]])
                self.assertTrue(processor.suspended_status.is_suspended)
        finally:
            processor.suspended_status.resume()

    def verify_duckduckgo_missing_first_page_link(self, client):
        import searx.network
        from searx.engines import engines
        from searx.extended_types import SXNG_Response

        def response(url, html):
            reply = SXNG_Response()
            reply.url = url
            reply.status_code = 200
            reply.content = html
            return reply

        params = {"q": "missing results link", "engines": "duckduckgo web", "format": "json", "language": "all"}
        engine = engines["duckduckgo web"]
        with (
            patch.object(engine, "get", side_effect=lambda url, **_: response(url, b"<html>Challenge</html>")) as first,
            patch.object(searx.network, "get") as followup,
        ):
            for query in [params["q"], "q" * 500]:
                failed = client.get("/search", query_string={**params, "q": query}).get_json()
                self.assertEqual(failed["results"], [])
                if len(query) == 500:
                    self.assertEqual(failed["unresponsive_engines"], [["duckduckgo web", "query too long"]])
                    self.assertEqual(failed["_engine_error_codes"], {"duckduckgo web": "QUERY_TOO_LONG"})
                else:
                    self.assertEqual(failed["unresponsive_engines"], [["duckduckgo web", "server API error"]])
                    self.assertNotIn("_engine_error_codes", failed)
                self.assertNotIn("_cache", failed)
            self.assertEqual(first.call_count, 1)
            followup.assert_not_called()

        def empty_results(url, **_):
            self.assertEqual(urlsplit(url).path, "/d.js")
            return response(url, b'{"results":[]}')

        html = b'<link id="deep_preload_link" href="https://links.duckduckgo.com/d.js?q=fixture">'
        with (
            patch.object(engine, "get", side_effect=lambda url, **_: response(url, html)),
            patch.object(searx.network, "get", side_effect=lambda url, **_: response(url, b'{"status":"unknown"}')),
        ):
            invalid = client.get("/search", query_string=params).get_json()
            self.assertEqual(invalid["results"], [])
            self.assertEqual(invalid["unresponsive_engines"], [["duckduckgo web", "missing results field"]])
            self.assertEqual(invalid["_engine_error_codes"], {"duckduckgo web": "MISSING_RESULTS"})
            self.assertNotIn("_cache", invalid)

        with (
            patch.object(engine, "get", side_effect=lambda url, **_: response(url, html)),
            patch.object(searx.network, "get", side_effect=empty_results),
        ):
            valid = client.get("/search", query_string=params).get_json()
            self.assertEqual(valid["results"], [])
            self.assertEqual(valid["unresponsive_engines"], [])
            self.assertEqual(valid["_cache"]["status"], "MISS")
            request_id = "a" * 32
            with self.assertLogs("searxng_mcp.backend_access", level="INFO") as seen:
                reused = client.get("/search", query_string=params, headers={"X-Request-ID": request_id}).get_json()
            self.assertEqual(reused["_cache"]["status"], "HIT")
            self.assertEqual(reused["_cache"]["fetched_at"], valid["_cache"]["fetched_at"])
            event = json.loads(seen.records[0].getMessage())
            self.assertEqual(event["request_id"], request_id)
            self.assertEqual(event["cache_status"], "HIT")
            self.assertNotIn(params["q"], seen.output[0])
