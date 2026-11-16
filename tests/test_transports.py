"""Verify identical MCP behavior over real STDIO and HTTP subprocesses."""

import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

SERVER = Path(__file__).resolve().parents[1] / "server.py"
ENGINES = [
    {"name": "fixture", "categories": ["it", "general"], "enabled": True, "shortcut": "fx"},
    {"name": "duckduckgo", "categories": ["general"], "enabled": True, "shortcut": "ddg"},
    {"name": "duckduckgo web", "categories": ["general"], "enabled": True, "shortcut": "ddgw"},
]
ROWS = [{"title": f"Fixture {i}", "url": f"https://example.org/{i}", "content": "検索結果", "engine": "fixture"} for i in range(10)]
ERROR_META = "searxng.moukaeritai.work/error"
ENGINE_ERRORS = {
    "timeout": "UPSTREAM_TIMEOUT",
    "Suspended: too many requests": "UPSTREAM_RATE_LIMITED",
    "CAPTCHA": "UPSTREAM_CAPTCHA",
    "localized error": "UPSTREAM_ENGINE_FAILURE",
    "server API error": "UPSTREAM_ENGINE_FAILURE",
}


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_and_stateless_http_discovery_calls_and_errors(self):
        requests = []
        raw_calls = []
        request_ids = set()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parsed = urlsplit(self.path)
                params = parse_qs(parsed.query)
                requests.append((parsed.path, params))
                query = params.get("q", [""])[0]
                status = 429 if query == "contract-private http429" else 200
                payload = {"results": ROWS, "unresponsive_engines": []}
                if parsed.path == "/config":
                    payload = {"engines": ENGINES}
                elif query == "contract-private empty":
                    payload["results"] = []
                elif query == "contract-private partial":
                    payload["unresponsive_engines"] = [["duckduckgo web", "CAPTCHA"]]
                elif query == "contract-private supplemental":
                    payload = {
                        "results": [], "unresponsive_engines": [], "language_applied": "fr",
                        "answers": [{"answer": "Supplementary", "engine": "answerer"}],
                        "infoboxes": [{"infobox": "Knowledge", "content": "A fact", "id": "https://example.org/fact"}],
                    }
                elif query.startswith("contract-private engine "):
                    reason = query.removeprefix("contract-private engine ")
                    payload = {"results": [], "unresponsive_engines": [["duckduckgo web", reason]],
                               "answers": [{"answer": "Supplementary", "engine": "answerer"}]}
                elif query == "contract-private disconnect":
                    self.close_connection = True
                    return
                body = b"<html>Not JSON</html>" if query == "contract-private malformed" else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        backend = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=lambda: backend.serve_forever(poll_interval=0.05), daemon=True)
        thread.start()
        env = {**os.environ, "SEARXNG_URL": f"http://127.0.0.1:{backend.server_port}"}
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        process = None
        stderr = tempfile.TemporaryFile(mode="w+")
        try:
            async def capture_http(response):
                if response.request.method != "POST" or not response.request.content:
                    return
                request = json.loads(response.request.content)
                if request.get("method") == "tools/call":
                    raw_calls.append((response.status_code, json.loads(await response.aread())))

            async def verify(session):
                initialization = await session.initialize()
                self.assertIn('engines=["duckduckgo web"]', initialization.instructions)
                tools = await session.list_tools()
                self.assertEqual({t.name for t in tools.tools}, {"searxng_search", "searxng_list_engines"})
                search = next(tool for tool in tools.tools if tool.name == "searxng_search")
                self.assertEqual(set(search.outputSchema["required"]), {"result", "search_info"})
                self.assertIn("all", search.inputSchema["properties"]["language"]["description"])
                self.assertIn('engines=["duckduckgo web"]', search.description)
                self.assertIn('engines=["duckduckgo web"]', search.inputSchema["properties"]["engines"]["description"])
                catalog = await session.call_tool("searxng_list_engines", {"category": "it"})
                self.assertFalse(catalog.isError)
                self.assertEqual(catalog.structuredContent["result"][0]["name"], "fixture")
                duckduckgo = await session.call_tool("searxng_list_engines", {"name_contains": "duckduckgo"})
                self.assertEqual([row["name"] for row in duckduckgo.structuredContent["result"]], ["duckduckgo web"])
                requests_before = len(requests)
                for arguments in (
                    {"query": "test", "engines": ["fixture", "duckduckgo"]},
                    {"query": "test !DDG", "engines": ["duckduckgo web"]},
                    {"query": "!duckduckgo test"},
                ):
                    blocked = await session.call_tool("searxng_search", arguments)
                    self.assertTrue(blocked.isError)
                    error = blocked.meta[ERROR_META]
                    self.assertEqual(error["code"], "ENGINE_UNSUPPORTED")
                    self.assertEqual(error["replacement_engine"], "duckduckgo web")
                    self.assertIn('engines=["duckduckgo web"]', blocked.content[0].text)
                self.assertEqual(len(requests), requests_before)
                success = await session.call_tool("searxng_search", {"query": "日本語", "engines": ["fixture"], "max_results": 10})
                self.assertFalse(success.isError)
                self.assertEqual(len(success.content),1)
                self.assertEqual(json.loads(success.content[0].text), success.structuredContent)
                self.assertEqual(success.structuredContent["search_info"]["returned_results"],10)
                self.assertEqual(success.structuredContent["result"][0]["content"], "検索結果")
                self.assertIsNone(success.structuredContent["search_info"]["language_applied"])
                invalid = await session.call_tool("searxng_search", {"query": "test", "engines": ["unknown"]})
                self.assertTrue(invalid.isError)
                self.assertEqual(invalid.meta[ERROR_META]["code"], "ENGINE_UNAVAILABLE")
                for label, length in [("empty", 0), ("partial", 5)]:
                    result = await session.call_tool("searxng_search", {"query": f"contract-private {label}", "language": "all"})
                    self.assertFalse(result.isError)
                    self.assertEqual(json.loads(result.content[0].text), result.structuredContent)
                    self.assertEqual(len(result.structuredContent["result"]), length)
                    expected = [["duckduckgo web", "CAPTCHA"]] if label == "partial" else []
                    self.assertEqual(result.structuredContent["search_info"]["unresponsive_engines"], expected)
                args = {"query": "contract-private supplemental", "language": "all"}
                for organic_only, length in [(False, 2), (True, 0)]:
                    result = await session.call_tool("searxng_search", {**args, "organic_only": organic_only})
                    self.assertFalse(result.isError)
                    self.assertEqual(json.loads(result.content[0].text), result.structuredContent)
                    self.assertEqual(len(result.structuredContent["result"]), length)
                    self.assertEqual(result.structuredContent["search_info"]["language_applied"], "fr")

                failures = [
                    (f"engine {reason}", {"engines": ["duckduckgo web"]}, code, [["duckduckgo web", reason]])
                    for reason, code in ENGINE_ERRORS.items()
                ] + [
                    ("http429", {}, "UPSTREAM_RATE_LIMITED", []),
                    ("disconnect", {}, "BACKEND_UNAVAILABLE", []),
                    ("malformed", {}, "INVALID_BACKEND_RESPONSE", []),
                ]
                for query, args, code, issues in failures:
                    with self.subTest(query=query):
                        result = await session.call_tool("searxng_search", {"query": f"contract-private {query}", "language": "all", **args})
                        self.assertTrue(result.isError)
                        self.assertIsNone(result.structuredContent)
                        error = result.meta[ERROR_META]
                        self.assertEqual(error["code"], code)
                        self.assertEqual(error["unresponsive_engines"], issues)
                        self.assertRegex(error["request_id"], r"^[0-9a-f]{32}$")
                        self.assertNotIn(error["request_id"], request_ids)
                        request_ids.add(error["request_id"])
                        self.assertIn(error["request_id"], result.content[0].text)
                recovery = await session.call_tool("searxng_search", {"query": "after-error"})
                self.assertFalse(recovery.isError)
                return success.structuredContent, {t.name: (t.inputSchema, t.outputSchema) for t in tools.tools}

            params = StdioServerParameters(command=sys.executable, args=[str(SERVER), "--transport", "stdio"], env=env)
            async with stdio_client(params, errlog=stderr) as (read, write):
                async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=15)) as session:
                    stdio_result, stdio_schemas = await verify(session)

            process = await asyncio.create_subprocess_exec(
                sys.executable, str(SERVER), "--transport", "streamable-http", "--port", str(port),
                env=env, stdout=stderr, stderr=stderr,
            )
            base = f"http://127.0.0.1:{port}"
            async with httpx.AsyncClient(timeout=10, event_hooks={"response": [capture_http]}) as client:
                for _ in range(200):
                    if process.returncode is not None:
                        stderr.seek(0)
                        self.fail("HTTP MCP server exited: " + stderr.read())
                    try:
                        health = await client.get(base + "/healthz")
                        if health.status_code == 200:
                            break
                    except httpx.ConnectError:
                        pass
                    await asyncio.sleep(0.05)
                else:
                    self.fail("HTTP MCP server did not start")
                self.assertEqual(health.json()["mcp_path"], "/mcp")
                async with streamable_http_client(base + "/mcp", http_client=client) as (read, write, session_id):
                    async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=15)) as session:
                        http_result, http_schemas = await verify(session)
                        self.assertIsNone(session_id())
                self.assertEqual(http_result, stdio_result)
                self.assertEqual(http_schemas, stdio_schemas)
                self.assertEqual(len(raw_calls), 20)
                for status, envelope in raw_calls:
                    self.assertEqual(status, 200)
                    result = envelope["result"]
                    if result["isError"]:
                        self.assertNotIn("structuredContent", result)
                        self.assertIn(ERROR_META, result["_meta"])
                    else:
                        self.assertIn("structuredContent", result)
                rejected = await client.post(base + "/mcp", headers={"Host": "untrusted.example"}, json={})
                self.assertEqual(rejected.status_code, 421)
            self.assertTrue(any(p.get("q") == ["日本語"] and p.get("engines") == ["fixture"] and "categories" not in p for _, p in requests))
            self.assertTrue(all("organic_only" not in params for _, params in requests))
            stderr.seek(0)
            logs = stderr.read()
            for request_id in request_ids:
                self.assertIn(f"request_id={request_id}", logs)
            self.assertNotIn("contract-private", logs)
        finally:
            if process is not None and process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
            stderr.close()
            backend.shutdown()
            backend.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
