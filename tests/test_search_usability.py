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
        self.assertEqual(response.result[0].retrieved_at,info.retrieved_at)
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
