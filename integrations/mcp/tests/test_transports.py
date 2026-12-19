"""Verify identical MCP behavior over real STDIO and HTTP subprocesses."""

import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from uuid import uuid4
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
PROBE_META = "searxng.moukaeritai.work/probe"
WEBMUX_CORRELATION_META = "webmux.moukaeritai.work/correlation_id"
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
        upstream_request_ids = []
        upstream_connections = {}
        upstream_cookies = []
        protocol_headers = {}
        raw_calls = []
        request_ids = set()
        correlation_requests = {}

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                parsed = urlsplit(self.path)
                params = parse_qs(parsed.query)
                requests.append((parsed.path, params))
                trace_id = self.headers.get("X-Request-ID")
                if trace_id is not None:
                    upstream_connections.setdefault(trace_id, []).append((parsed.path, self.client_address[1]))
                if "Cookie" in self.headers:
                    upstream_cookies.append(self.headers["Cookie"])
                if parsed.path == "/search":
                    upstream_request_ids.append(self.headers.get("X-Request-ID"))
                query = params.get("q", [""])[0]
                status = 429 if query == "contract-private http429" else 200
                payload = {"results": ROWS, "unresponsive_engines": []}
                if parsed.path == "/config":
                    payload = {"engines": ENGINES}
                elif query == "contract-private empty":
                    payload["results"] = []
                elif query == "contract-private partial":
                    payload["unresponsive_engines"] = [["duckduckgo web", "CAPTCHA"]]
                elif query == "contract-private unknown-diag":
                    payload.pop("unresponsive_engines")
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
                elif query == "contract-private too-long":
                    payload = {
                        "results": [],
                        "unresponsive_engines": [["duckduckgo web", "query too long"]],
                        "_engine_error_codes": {"duckduckgo web": "QUERY_TOO_LONG"},
                    }
                elif query == "contract-private missing-results":
                    payload = {
                        "results": [],
                        "unresponsive_engines": [["duckduckgo web", "missing results field"]],
                        "_engine_error_codes": {"duckduckgo web": "MISSING_RESULTS"},
                    }
                elif query == "contract-private disconnect":
                    self.close_connection = True
                    return
                body = b"<html>Not JSON</html>" if query == "contract-private malformed" else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Set-Cookie", "test-cookie=backend-only; Path=/")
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
                method = request.get("method")
                if method in {"initialize", "tools/list", "tools/call"}:
                    protocol_headers[response.headers["X-Request-ID"]] = method
                if method == "tools/call":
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
                success = await session.call_tool(
                    "searxng_search", {"query": "日本語", "engines": ["fixture"], "max_results": 10},
                    meta={PROBE_META: True},
                )
                self.assertFalse(success.isError)
                self.assertEqual(len(success.content),1)
                self.assertEqual(json.loads(success.content[0].text), success.structuredContent)
                self.assertEqual(success.structuredContent["search_info"]["returned_results"],10)
                self.assertEqual(success.structuredContent["result"][0]["content"], "検索結果")
                self.assertIsNone(success.structuredContent["search_info"]["language_applied"])
                success_id = success.structuredContent["search_info"]["request_id"]
                self.assertRegex(success_id, r"^[0-9a-f]{32}$")
                self.assertNotIn(success_id, request_ids)
                request_ids.add(success_id)
                self.assertEqual(upstream_request_ids[-1], success_id)
                requests_before = len(requests)
                catalog = await session.call_tool("searxng_list_engines", {"category": "it"})
                self.assertFalse(catalog.isError)
                self.assertEqual(catalog.structuredContent["result"][0]["name"], "fixture")
                duckduckgo = await session.call_tool("searxng_list_engines", {"name_contains": "duckduckgo"})
                self.assertEqual([row["name"] for row in duckduckgo.structuredContent["result"]], ["duckduckgo web"])
                self.assertEqual(len(requests), requests_before)
                invalid = await session.call_tool("searxng_search", {"query": "test", "engines": ["unknown"]})
                self.assertTrue(invalid.isError)
                self.assertEqual(invalid.meta[ERROR_META]["code"], "ENGINE_UNAVAILABLE")
                self.assertEqual(success.structuredContent["search_info"]["outcome"], "success")
                for label, length, expected_outcome in [("empty", 0, "empty"), ("partial", 5, "partial"), ("unknown-diag", 5, "unknown")]:
                    result = await session.call_tool("searxng_search", {"query": f"contract-private {label}", "language": "all"})
                    self.assertFalse(result.isError)
                    self.assertEqual(json.loads(result.content[0].text), result.structuredContent)
                    self.assertEqual(len(result.structuredContent["result"]), length)
                    expected = [["duckduckgo web", "CAPTCHA"]] if label == "partial" else []
                    self.assertEqual(result.structuredContent["search_info"]["unresponsive_engines"], expected)
                    self.assertEqual(result.structuredContent["search_info"]["outcome"], expected_outcome)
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
                    ("missing-results", {"engines": ["duckduckgo web"]}, "UPSTREAM_ENGINE_FAILURE",
                     [["duckduckgo web", "missing results field"]]),
                    ("too-long", {"engines": ["duckduckgo web"]}, "QUERY_TOO_LONG", [["duckduckgo web", "query too long"]]),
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
                        self.assertEqual(upstream_request_ids[-1], error["request_id"])
                        if code == "QUERY_TOO_LONG":
                            self.assertIn("499", result.content[0].text)
                        if query == "missing-results":
                            self.assertEqual(error["engine_error_codes"], {"duckduckgo web": "MISSING_RESULTS"})
                            self.assertIn("without a results field", result.content[0].text)
                            self.assertIn("Retry once", error["guidance"])
                        if query.startswith("engine "):
                            self.assertIn("choose another engine explicitly", error["guidance"])
                            self.assertIn(error["guidance"], result.content[0].text)
                        if query in ("engine CAPTCHA", "engine Suspended: too many requests"):
                            self.assertIn("Avoid immediate retries", error["guidance"])
                invalid = await session.call_tool("searxng_search", {"query": "contract-private invalid", "max_results": 0})
                self.assertTrue(invalid.isError)
                self.assertEqual(invalid.meta[ERROR_META]["code"], "INVALID_ARGUMENTS")
                request_ids.add(invalid.meta[ERROR_META]["request_id"])
                correlation_id = uuid4().hex
                recovery = await session.call_tool(
                    "searxng_search", {"query": "after-error"},
                    meta={WEBMUX_CORRELATION_META: correlation_id},
                )
                self.assertFalse(recovery.isError)
                correlation_requests[recovery.structuredContent["search_info"]["request_id"]] = correlation_id
                return success_id, success.structuredContent, {t.name: (t.inputSchema, t.outputSchema) for t in tools.tools}

            params = StdioServerParameters(command=sys.executable, args=[str(SERVER), "--transport", "stdio"], env=env)
            async with stdio_client(params, errlog=stderr) as (read, write):
                async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=15)) as session:
                    stdio_id, stdio_result, stdio_schemas = await verify(session)

            process = await asyncio.create_subprocess_exec(
                sys.executable, str(SERVER), "--transport", "streamable-http", "--port", str(port),
                env=env, stdout=stderr, stderr=stderr,
            )
            base = f"http://127.0.0.1:{port}"
            async with httpx.AsyncClient(
                timeout=10, headers={"X-SearXNG-Ingress": "caddy", "X-Request-ID": "caller-supplied"},
                event_hooks={"response": [capture_http]},
            ) as client:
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
                        http_id, http_result, http_schemas = await verify(session)
                        self.assertIsNone(session_id())
                del http_result["search_info"]["request_id"], stdio_result["search_info"]["request_id"]
                self.assertEqual(http_result, stdio_result)
                self.assertEqual(http_schemas, stdio_schemas)
                self.assertEqual(len(raw_calls), 24)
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
            completed = [json.loads(line) for line in logs.splitlines() if line.startswith('{"event": "search_completed"')]
            self.assertEqual(len(completed), 44)
            by_id = {event["request_id"]: event for event in completed}
            self.assertEqual(len(by_id), len(completed))
            self.assertLessEqual(request_ids, by_id.keys())
            self.assertLessEqual(set(upstream_request_ids), by_id.keys())
            incoming = [json.loads(line) for line in logs.splitlines() if line.startswith('{"event": "mcp_request"')]
            self.assertEqual(
                {event["request_id"]: event["method"] for event in incoming if event["ingress"] == "caddy"},
                protocol_headers,
            )
            self.assertEqual(
                {event["method"] for event in incoming if event["ingress"] == "stdio"},
                {"initialize", "tools/list", "tools/call"},
            )
            self.assertEqual(
                {event["request_id"] for event in incoming if event["method"] == "tools/call"} & by_id.keys(),
                by_id.keys(),
            )
            self.assertNotIn("caller-supplied", protocol_headers)
            self.assertEqual(upstream_cookies, [])
            for trace_id, transport in [(stdio_id, "stdio"), (http_id, "http")]:
                event = by_id[trace_id]
                self.assertEqual(event["transport"], transport)
                self.assertEqual(event["ingress"], "stdio" if transport == "stdio" else "caddy")
                config_call, search_call = upstream_connections[trace_id]
                self.assertEqual((config_call[0], search_call[0]), ("/config", "/search"))
                self.assertEqual(config_call[1], search_call[1])
                self.assertEqual(event["traffic"], "probe")
                self.assertEqual(event["returned_results"], 10)
                self.assertEqual(event["selected_engines"], ["fixture"])
                self.assertEqual(event["observed_engines"], ["fixture"])
                self.assertEqual(event["backend_http_status"], 200)
                self.assertGreaterEqual(event["duration_ms"], 0)
            self.assertEqual({event["outcome"] for event in completed}, {"success", "empty", "partial", "unknown", "input_error", "upstream_error"})
            self.assertTrue(all(event["engine_failure_reasons"] == {"duckduckgo web": "UPSTREAM_CAPTCHA"}
                                for event in completed if event["outcome"] == "partial"))
            self.assertEqual([e["outcome"] for e in completed if e["error_code"] == "QUERY_TOO_LONG"], ["input_error", "input_error"])
            self.assertEqual([e["outcome"] for e in completed if e["error_code"] == "INVALID_ARGUMENTS"], ["input_error", "input_error"])
            self.assertEqual(sum(e["traffic"] == "unlabeled" for e in completed), 40)
            self.assertEqual(sum(e["traffic"] == "correlated" for e in completed), 2)
            for request_id, correlation_id in correlation_requests.items():
                self.assertEqual(by_id[request_id].get("correlation_id"), correlation_id)
                self.assertEqual(by_id[request_id]["traffic"], "correlated")
            self.assertNotIn("contract-private", logs)
            self.assertNotIn("検索結果", logs)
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
