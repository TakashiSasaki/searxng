"""Search routing and complete result reporting contracts.

Copyright (c) 2026 佐々木隆志 (Takashi Sasaki) <takashi316@gmail.com> (https://x.com/TakashiSasaki)
"""
import unittest
import httpx
from mcp.server.fastmcp.exceptions import ToolError
import server
import test_server as fixtures


class SearchUsabilityTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.SearchTests.setUp
    backend = fixtures.SearchTests.backend

    async def test_implicit_japanese_search_uses_available_broad_engines_not_wiby(self):
        requests = []
        engines = [
            {"name": name, "categories": ["general"], "enabled": True}
            for name in ["bing", "brave", "wiby", "duckduckgo", "duckduckgo web"]
        ]
        def handler(request):
            requests.append(request)
            return httpx.Response(200,json={"engines":engines} if request.url.path=="/config" else {"results":[fixtures.ROW]*12})
        with self.backend(handler): response=await server.searxng_search("Amazon 整備済み品 16TB HDD",max_results=10)
        self.assertEqual(requests[-1].url.params["engines"], "bing,brave,duckduckgo web")
        self.assertNotIn("mcp_exclude_duckduckgo_html", requests[-1].url.params)
        self.assertNotIn("categories",requests[-1].url.params)
        self.assertEqual(response.search_info.selection_mode,"japanese_web_profile")
        self.assertEqual(response.search_info.backend_results,12)
        self.assertEqual(response.search_info.returned_results,10)
        self.assertFalse(response.search_info.shortfall)

    async def test_explicit_engine_retains_control_even_for_japanese(self):
        requests=[]
        def handler(request):
            requests.append(request)
            return httpx.Response(200,json={"engines":[{"name":"wiby","categories":["general"],"enabled":True}]} if request.url.path=="/config" else {"results":[fixtures.ROW]})
        with self.backend(handler): response=await server.searxng_search("日本語",engines=["wiby"])
        self.assertEqual(requests[-1].url.params["engines"],"wiby")
        self.assertNotIn("mcp_exclude_duckduckgo_html", requests[-1].url.params)
        self.assertEqual(response.search_info.selection_mode,"explicit")

    async def test_partial_cached_results_expose_counts_failures_and_original_time(self):
        payload={"results":[fixtures.ROW],"unresponsive_engines":[["bing","timeout"]],
                 "_cache":{"status":"HIT","fetched_at":"2026-10-31T00:00:00+00:00"}}
        with self.backend(lambda request:httpx.Response(200,json=payload)):
            response=await server.searxng_search("test",language="en-US",max_results=10)
        info=response.search_info
        self.assertEqual(info.returned_results,1)
        self.assertTrue(info.shortfall)
        self.assertEqual(info.unresponsive_engines,[["bing","timeout"]])
        self.assertEqual(info.engine_error_codes, {"bing": "UPSTREAM_TIMEOUT"})
        self.assertFalse(hasattr(response.result[0], "retrieved_at"))
        self.assertTrue(any("force_refresh" in warning for warning in info.warnings))

    async def test_category_translation_shortcuts_and_catalog_failure_preserve_fallback(self):
        for args in ({"query":"python","categories":["it"]}, {"query":"en-ja hello"},
                     {"query":"!wiby 日本語"}, {"query":"Python","language":"en-US"}):
            requests=[]
            def handler(request):
                requests.append(request)
                return httpx.Response(200,json={"results":[fixtures.ROW]})
            with self.backend(handler): response=await server.searxng_search(**args)
            self.assertEqual(len(requests),1)
            self.assertEqual(requests[-1].url.params["mcp_exclude_duckduckgo_html"], "1")
            self.assertEqual(response.search_info.selection_mode,"category_defaults")
        def handler(request):
            return httpx.Response(503) if request.url.path=="/config" else httpx.Response(200,json={"results":[fixtures.ROW]})
        with self.backend(handler): response=await server.searxng_search("日本語")
        self.assertEqual(response.search_info.selection_mode,"category_defaults")
        self.assertTrue(response.search_info.warnings)

    async def test_explicit_search_excludes_html_when_category_shortcut_can_override_it(self):
        def handler(request):
            if request.url.path == "/config":
                return httpx.Response(200, json={"engines": fixtures.ENGINE_ROWS})
            self.assertEqual(request.url.params["mcp_exclude_duckduckgo_html"], "1")
            return httpx.Response(200, json={"results": [fixtures.ROW]})

        with self.backend(handler):
            await server.searxng_search("test !web", engines=["test-engine"])

    async def test_observed_engines_include_all_valid_backend_rows_and_silent_engines_are_not_failed(self):
        rows = [
            {**fixtures.ROW, "engine": "duckduckgo web", "engines": ["duckduckgo web"]},
            {**fixtures.ROW, "url": "https://example.org/2", "engine": "yahoo", "engines": ["yahoo"]},
            {**fixtures.ROW, "url": "https://example.org/3", "engine": "bing", "engines": ["bing"]},
        ]
        engines = [
            {"name": name, "categories": ["general"], "enabled": True}
            for name in ["bing", "duckduckgo web", "yahoo"]
        ]
        def handler(request):
            if request.url.path == "/config":
                return httpx.Response(200, json={"engines": engines})
            return httpx.Response(200, json={"results": rows, "unresponsive_engines": []})
        with self.backend(handler):
            response = await server.searxng_search("NASA Voyager 1", max_results=2)
        info = response.search_info
        self.assertEqual(info.returned_results, 2)
        self.assertEqual(info.backend_results, 3)
        self.assertEqual(info.observed_engines, ["bing", "duckduckgo web", "yahoo"])
        self.assertEqual(info.unresponsive_engines, [])
        self.assertEqual(info.outcome, "success")

        # An engine absent from results and unresponsive_engines is not treated as failed.
        with self.backend(handler):
            partial_rows = await server.searxng_search("NASA Voyager 1", engines=["bing", "yahoo"], max_results=1)
        self.assertEqual(partial_rows.search_info.unresponsive_engines, [])
        self.assertEqual(partial_rows.search_info.outcome, "success")

    async def test_distinguish_success_partial_empty_and_unknown_diagnostics(self):
        success_payload = {"results": [fixtures.ROW], "unresponsive_engines": []}
        with self.backend(lambda _r: httpx.Response(200, json=success_payload)):
            success = await server.searxng_search("test", language="en-US", max_results=1)
        self.assertEqual(success.search_info.outcome, "success")
        self.assertEqual(success.search_info.unresponsive_engines, [])

        partial_payload = {
            "results": [fixtures.ROW],
            "unresponsive_engines": [["duckduckgo web", "missing results field"]],
            "_engine_error_codes": {"duckduckgo web": "MISSING_RESULTS"},
        }
        with self.backend(lambda _r: httpx.Response(200, json=partial_payload)):
            partial = await server.searxng_search("test", language="en-US", max_results=1)
        self.assertEqual(partial.search_info.outcome, "partial")
        self.assertEqual(partial.search_info.engine_error_codes, {"duckduckgo web": "MISSING_RESULTS"})
        self.assertTrue(any("duckduckgo web: missing results field" in w for w in partial.search_info.warnings))

        empty_payload = {"results": [], "unresponsive_engines": []}
        with self.backend(lambda _r: httpx.Response(200, json=empty_payload)):
            empty = await server.searxng_search("test", language="en-US", max_results=5)
        self.assertEqual(empty.search_info.outcome, "empty")
        self.assertEqual(empty.search_info.unresponsive_engines, [])
        self.assertTrue(any("no upstream engine failures were reported" in w for w in empty.search_info.warnings))

        unknown_diag_payload = {"results": [fixtures.ROW]}
        with self.backend(lambda _r: httpx.Response(200, json=unknown_diag_payload)):
            unknown = await server.searxng_search("test", language="en-US", max_results=1)
        self.assertEqual(unknown.search_info.outcome, "unknown")
        self.assertTrue(any("upstream failure status is unknown" in w for w in unknown.search_info.warnings))
