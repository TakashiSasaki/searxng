"""Deterministic HTTP boundary tests and a real MCP STDIO protocol test."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

REAL_CLIENT = httpx.AsyncClient
ROW = {
    "title": "<b>SearXNG</b> &amp; MCP",
    "url": "https://docs.searxng.org/",
    "content": "<p>Private <em>web search</em>.</p><p>日本語</p>",
    "engine": "test-engine",
}
ENGINE_ROWS = [
    {"name": "test-engine", "categories": ["general", "it"], "enabled": False, "shortcut": "te", "language_support": True, "time_range_support": False},
    {"name": "default-engine", "categories": ["general"], "enabled": True, "shortcut": "de"},
]


class SearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = patch.dict(
            os.environ,
            {"SEARXNG_URL": "http://localhost:8080", "SEARXNG_TIMEOUT": "3"},
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    @contextmanager
    def backend(self, handler):
        def factory(**kwargs):
            return REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

        with patch("server.httpx.AsyncClient", side_effect=factory):
            yield

    async def test_engine_catalog_shares_refresh_and_expires(self):
        now = 100.0
        requests = []
        failed = False

        async def handler(request):
            requests.append(request.url.host)
            await asyncio.sleep(0)
            if failed:
                return httpx.Response(200, json={"engines": "invalid"})
            return httpx.Response(200, json={"engines": ENGINE_ROWS})

        with self.backend(handler), patch("server.monotonic", side_effect=lambda: now):
            async with server.mcp.backend_connection():
                catalog, enabled = await asyncio.gather(
                    server.searxng_list_engines(), server.searxng_list_engines(enabled_only=True),
                )
                self.assertEqual(len(catalog), 2)
                self.assertEqual([engine.name for engine in enabled], ["default-engine"])
                self.assertEqual(requests, ["localhost"])
                now += server.ENGINE_CATALOG_TTL
                failed = True
                with self.assertRaises(server.SearchBackendError) as error:
                    await server.searxng_list_engines()
                self.assertEqual(error.exception.code, "INVALID_BACKEND_RESPONSE")
                failed = False
                await server.searxng_list_engines()
                self.assertEqual(requests, ["localhost"] * 3)
                with patch.dict(os.environ, {"SEARXNG_URL": "http://127.0.0.1:8081"}):
                    await server.searxng_list_engines()
                self.assertEqual(requests, ["localhost"] * 3 + ["127.0.0.1"])

    async def test_encoded_query_defaults_and_result_limit(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"results": [ROW] * 7})

        query = "日本語 & format=html + MCP"
        with self.backend(handler):
            results = (await server.searxng_search(query)).result
        self.assertEqual(len(results), 5)
        self.assertEqual(results[0].title, "SearXNG & MCP")
        self.assertEqual(results[0].content, "Private web search. 日本語")
        self.assertEqual(results[0].engine, "test-engine")
        params = requests[-1].url.params
        self.assertEqual(params["q"], query)
        self.assertEqual(params["format"], "json")
        self.assertEqual(params["categories"], "general")
        self.assertEqual(params["language"], "ja-JP")
        self.assertNotIn("time_range", params)
        self.assertEqual(requests[0].headers["accept"], "application/json")

    async def test_refresh_and_cache_provenance(self):
        seen = []
        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={
                "results": [ROW],
                "_cache": {"status": "REFRESH", "fetched_at": "2026-10-31T09:00:00+00:00"},
            })
        with self.backend(handler):
            resp = await server.searxng_search("MCP", force_refresh=True)
        self.assertEqual(seen[-1].headers["cache-control"], "no-cache")
        self.assertEqual(resp.search_info.cache_status, "REFRESH")
        self.assertEqual(resp.search_info.retrieved_at, "2026-10-31T09:00:00+00:00")
        self.assertFalse(hasattr(resp.result[0], "cache_status"))

    async def test_custom_parameters_and_base_path(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"results": [ROW] * 4})

        os.environ["SEARXNG_URL"] = "https://search.example.test/searx/"
        with self.backend(handler):
            results = (await server.searxng_search(
                "MCP", categories=["it", "science"], language="all",
                time_range="week", max_results=2,
            )).result
        self.assertEqual(len(results), 2)
        self.assertEqual(seen[0].url.path, "/searx/search")
        self.assertEqual(seen[0].url.params["categories"], "it,science")
        self.assertEqual(seen[0].url.params["language"], "all")
        self.assertEqual(seen[0].url.params["time_range"], "week")

    async def test_engine_listing_and_filters(self):
        with self.backend(lambda r: httpx.Response(200, json={"engines": ENGINE_ROWS})):
            engines = await server.searxng_list_engines()
            self.assertEqual([e.name for e in engines], ["default-engine", "test-engine"])
            self.assertFalse(engines[1].enabled_by_default)
            self.assertTrue(engines[1].language_support)
            self.assertEqual([e.name for e in await server.searxng_list_engines(category="it")], ["test-engine"])
            self.assertEqual([e.name for e in await server.searxng_list_engines(name_contains="TEST")], ["test-engine"])
            self.assertEqual([e.name for e in await server.searxng_list_engines(enabled_only=True)], ["default-engine"])
            self.assertEqual(await server.searxng_list_engines(category="missing"), [])

    async def test_invalid_engine_catalog(self):
        for payload in [{}, {"engines": {}}, {"engines": [None, {"name": "bad", "categories": "general"}]}]:
            with self.subTest(payload=payload):
                with self.backend(lambda r: httpx.Response(200, json=payload)):
                    with self.assertRaises(ToolError):
                        await server.searxng_list_engines()
        for arguments in [{"category": " "}, {"name_contains": " "}]:
            with self.subTest(arguments=arguments):
                with self.assertRaises(ToolError):
                    await server.mcp.call_tool("searxng_list_engines", arguments)

    async def test_explicit_engines_do_not_add_category_engines(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"engines": ENGINE_ROWS} if request.url.path.endswith("/config") else {"results": [ROW]})

        os.environ["SEARXNG_URL"] = "http://localhost:8080/prefix/"
        with self.backend(handler):
            results = (await server.searxng_search(
                "python", categories=["news"], engines=["test-engine", "test-engine"]
            )).result
        self.assertEqual(results[0].engine, "test-engine")
        self.assertEqual([r.url.path for r in requests], ["/prefix/config", "/prefix/search"])
        self.assertEqual(requests[-1].url.params["engines"], "test-engine")
        self.assertNotIn("categories", requests[-1].url.params)

    async def test_unknown_engine_cannot_fallback_to_defaults(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"engines": ENGINE_ROWS})

        with self.backend(handler):
            with self.assertRaisesRegex(ToolError, "Unknown or unavailable.*typo"):
                (await server.searxng_search("python", engines=["test-engine", "typo"])).result
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].url.path, "/config")

    async def test_optional_fields_engine_fallback_and_invalid_rows(self):
        row = {"title": "Valid", "url": "https://example.org", "engines": ["a", "b"]}
        invalid = [None, {"title": "Bad", "url": "javascript:alert(1)"}, {"url": "https://example.org"}]
        with self.backend(lambda r: httpx.Response(200, json={"results": invalid + [row, ROW]})):
            results = (await server.searxng_search("MCP", max_results=1)).result
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].engine, "a, b")
        self.assertEqual(results[0].content, "")

    async def test_legitimate_empty_results(self):
        with self.backend(lambda r: httpx.Response(200, json={"results": [], "unresponsive_engines": []})):
            self.assertEqual((await server.searxng_search("no matches")).result, [])

    async def test_translation_answers_preserve_examples(self):
        payload = {"results": [], "answers": [{
            "url": "https://translate.example.org/en/ja/hello", "engine": "translator",
            "translations": [{"text": "", "examples": ["hello : こんにちは"], "synonyms": []}],
        }]}
        with self.backend(lambda r: httpx.Response(200, json=payload)):
            results = (await server.searxng_search("en-ja hello")).result
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].content, "hello : こんにちは")
        self.assertEqual(results[0].engine, "translator")
        self.assertEqual(results[0].url, "https://translate.example.org/en/ja/hello")

    async def test_answer_and_infobox_sources(self):
        payload = {
            "results": [],
            "answers": [{"answer": "sunny", "url": "https://weather.example.org/Tokyo", "engine": "weather"}],
            "infoboxes": [{"infobox": "Python", "content": "Programming language", "id": "https://example.org/Python", "engine": "knowledge"}],
        }
        with self.backend(lambda r: httpx.Response(200, json=payload)):
            results = (await server.searxng_search("Python", max_results=2)).result
        self.assertEqual([r.engine for r in results], ["weather", "knowledge"])
        self.assertEqual(results[1].title, "Python")
        self.assertEqual(results[1].url, "https://example.org/Python")

    async def test_answer_without_url_links_to_same_local_search(self):
        payload = {"results": [], "answers": [{"answer": "hello", "engine": "local-answer"}]}
        with self.backend(lambda r: httpx.Response(200, json=payload)):
            result = ((await server.searxng_search("hello & world", language="all")).result)[0]
        url = httpx.URL(result.url)
        self.assertEqual(url.host, "localhost")
        self.assertEqual(url.path, "/search")
        self.assertEqual(url.params["q"], "hello & world")
        self.assertNotIn("format", url.params)

    async def test_blank_auxiliary_answers_are_not_fabricated_results(self):
        payload = {"results": [], "unresponsive_engines": [],
                   "answers": [{}, {"translations": [{"text": ""}]}], "infoboxes": [{}]}
        with self.backend(lambda r: httpx.Response(200, json=payload)):
            self.assertEqual((await server.searxng_search("no matches")).result, [])

    async def test_structured_weather_answer_preserves_zero_values_and_units(self):
        payload = {"results": [], "answers": [{
            "engine": "openmeteo", "template": "answer/weather.html", "url": None,
            "current": {
                "location": {"name": "Tokyo"}, "condition": "clear sky",
                "temperature": {"val": 0, "unit": "°C"},
                "humidity": {"val": 0}, "wind_speed": {"val": 2.3, "unit": "km/h"},
            },
        }]}
        with self.backend(lambda r: httpx.Response(200, json=payload)):
            result = ((await server.searxng_search("Tokyo")).result)[0]
        self.assertEqual(result.title, "Weather: Tokyo")
        self.assertIn("Temperature: 0 °C", result.content)
        self.assertIn("Humidity: 0 %", result.content)
        self.assertIn("Wind: 2.3 km/h", result.content)
        self.assertEqual(result.engine, "openmeteo")

    async def test_upstream_engine_failures_are_not_empty_success(self):
        payload = {"results": [], "unresponsive_engines": [["google", "CAPTCHA"]]}
        with self.backend(lambda r: httpx.Response(200, json=payload)):
            with self.assertRaisesRegex(ToolError, "upstream engine failures"):
                (await server.searxng_search("MCP")).result

    async def test_http_errors_have_actionable_messages(self):
        for status, message in [(400, "settings.yml"), (403, "settings.yml"),
                                (429, "rate limit"), (503, "HTTP 503"), (302, "redirects")]:
            with self.subTest(status=status):
                with self.backend(lambda r: httpx.Response(status)):
                    with self.assertRaisesRegex(ToolError, message):
                        (await server.searxng_search("MCP")).result

    async def test_html_response_explains_json_and_wrong_endpoint(self):
        with self.backend(lambda r: httpx.Response(200, text="<html>Another app</html>")):
            with self.assertRaisesRegex(ToolError, "SEARXNG_URL.*search.formats"):
                (await server.searxng_search("MCP")).result

    async def test_malformed_payloads_fail(self):
        for payload in [[], {}, {"results": {}}, {"error": "failed", "results": []},
                        {"results": []}, {"results": [], "unresponsive_engines": ["duckduckgo"]},
                        {"results": [{"title": "Bad", "url": "file:///etc/passwd"}]}]:
            with self.subTest(payload=payload):
                with self.backend(lambda r: httpx.Response(200, json=payload)):
                    with self.assertRaises(ToolError):
                        (await server.searxng_search("MCP")).result

    async def test_network_errors(self):
        for error, message in [(httpx.ConnectError, "Cannot connect"),
                               (httpx.ReadTimeout, "timed out"),
                               (httpx.RemoteProtocolError, "request failed")]:
            def handler(request):
                raise error("simulated", request=request)

            with self.subTest(error=error):
                with self.backend(handler):
                    with self.assertRaisesRegex(ToolError, message):
                        (await server.searxng_search("MCP")).result

    async def test_schema_and_whitespace_validation(self):
        invalid_arguments = [
            {}, {"query": " "}, {"query": "MCP", "max_results": 0},
            {"query": "MCP", "max_results": 51},
            {"query": "MCP", "max_results": True},
            {"query": "MCP", "categories": []},
            {"query": "MCP", "categories": [" "]},
            {"query": "MCP", "categories": ["it,news"]},
            {"query": "MCP", "language": " "},
            {"query": "MCP", "time_range": "decade"},
            {"query": "MCP", "engines": []},
            {"query": "MCP", "engines": [" "]},
            {"query": "MCP", "engines": ["google,bing"]},
        ]
        for arguments in invalid_arguments:
            with self.subTest(arguments=arguments):
                result = await server.mcp.call_tool("searxng_search", arguments)
                self.assertTrue(result.isError)
                self.assertEqual(result.meta[server.SEARCH_ERROR_META]["code"], "INVALID_ARGUMENTS")

    def test_invalid_url_configuration(self):
        for value in ["", "localhost:8080", "ftp://localhost", "http://user:secret@localhost",
                      "http://localhost?q=test", "http://localhost/#fragment", "http://[bad"]:
            with self.subTest(value=value):
                os.environ["SEARXNG_URL"] = value
                with self.assertRaises(ToolError):
                    server.connection_settings()

    def test_invalid_timeout_configuration(self):
        for value in ["0", "-1", "nan", "inf", "bad"]:
            with self.subTest(value=value):
                os.environ["SEARXNG_TIMEOUT"] = value
                with self.assertRaises(ToolError):
                    server.connection_settings()


class StdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_success_errors_and_recovery(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parsed = urlsplit(self.path)
                params = parse_qs(parsed.query)
                requests.append((parsed.path, params))
                query = params.get("q", [""])[0]
                status = 403 if query == "forbidden" else 200
                payload = {"engines": ENGINE_ROWS} if parsed.path.endswith("/config") else {"results": [ROW] * 3}
                body = b"<html>not json</html>" if query == "html" else json.dumps(payload).encode()
                if query == "slow":
                    time.sleep(0.6)
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # The timeout case intentionally closes its connection.

            def log_message(self, *args):
                pass

        fixture = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=lambda: fixture.serve_forever(poll_interval=0.05), daemon=True)
        thread.start()
        try:
            env = dict(os.environ)
            env.update({"SEARXNG_URL": f"http://127.0.0.1:{fixture.server_port}/prefix", "SEARXNG_TIMEOUT": "0.2"})
            parameters = StdioServerParameters(
                command=sys.executable,
                args=[str(Path(server.__file__).resolve())],
                env=env,
            )
            with tempfile.TemporaryFile(mode="w+") as stderr:
                async with stdio_client(parameters, errlog=stderr) as (read, write):
                    async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=15)) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        tool = next(t for t in tools.tools if t.name == "searxng_search")
                        self.assertEqual(tool.inputSchema["required"], ["query"])
                        self.assertEqual(tool.inputSchema["properties"]["categories"]["default"], ["general"])
                        listed = await session.call_tool("searxng_list_engines", {"category": "it"})
                        self.assertFalse(listed.isError)
                        self.assertEqual(listed.structuredContent["result"][0]["name"], "test-engine")
                        self.assertFalse(listed.structuredContent["result"][0]["enabled_by_default"])
                        for query, expected in [("forbidden", "settings.yml"), ("html", "non-JSON"), ("slow", "timed out")]:
                            result = await session.call_tool("searxng_search", {"query": query})
                            self.assertTrue(result.isError)
                            self.assertIn(expected, result.content[0].text)
                        invalid = await session.call_tool("searxng_search", {"query": "MCP", "max_results": 0})
                        self.assertTrue(invalid.isError)
                        success = await session.call_tool("searxng_search", {"query": "日本語 & MCP", "max_results": 2})
                        self.assertFalse(success.isError)
                        self.assertEqual(len(success.structuredContent["result"]), 2)
                        self.assertEqual(success.structuredContent["result"][0]["title"], "SearXNG & MCP")
                        targeted = await session.call_tool("searxng_search", {"query": "targeted", "engines": ["test-engine"]})
                        self.assertFalse(targeted.isError)
                        self.assertEqual(requests[-1][1]["engines"], ["test-engine"])
                        self.assertNotIn("categories", requests[-1][1])
                        unknown = await session.call_tool("searxng_search", {"query": "unknown", "engines": ["typo"]})
                        self.assertTrue(unknown.isError)
            self.assertTrue(all(path in {"/prefix/search", "/prefix/config"} for path, _ in requests))
        finally:
            fixture.shutdown()
            fixture.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
