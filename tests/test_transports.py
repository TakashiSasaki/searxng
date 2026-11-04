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
ENGINES = [{"name": "fixture", "categories": ["it", "general"], "enabled": True, "shortcut": "fx"}]
ROWS = [{"title": f"Fixture {i}", "url": f"https://example.org/{i}", "content": "検索結果", "engine": "fixture"} for i in range(10)]


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_and_stateless_http_discovery_calls_and_errors(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parsed = urlsplit(self.path)
                params = parse_qs(parsed.query)
                requests.append((parsed.path, params))
                payload = {"engines": ENGINES} if parsed.path == "/config" else {"results": ROWS}
                body = json.dumps(payload).encode()
                self.send_response(200)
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
            async def verify(session):
                await session.initialize()
                tools = await session.list_tools()
                self.assertEqual({t.name for t in tools.tools}, {"searxng_search", "searxng_list_engines"})
                catalog = await session.call_tool("searxng_list_engines", {"category": "it"})
                self.assertFalse(catalog.isError)
                self.assertEqual(catalog.structuredContent["result"][0]["name"], "fixture")
                success = await session.call_tool("searxng_search", {"query": "日本語", "engines": ["fixture"], "max_results": 10})
                self.assertFalse(success.isError)
                self.assertEqual(len(success.content),1)
                self.assertEqual(len(json.loads(success.content[0].text)["result"]),10)
                self.assertEqual(success.structuredContent["search_info"]["returned_results"],10)
                self.assertEqual(success.structuredContent["result"][0]["content"], "検索結果")
                invalid = await session.call_tool("searxng_search", {"query": "test", "engines": ["unknown"]})
                self.assertTrue(invalid.isError)
                recovery = await session.call_tool("searxng_search", {"query": "after-error"})
                self.assertFalse(recovery.isError)
                return success.structuredContent, {t.name: t.inputSchema for t in tools.tools}

            params = StdioServerParameters(command=sys.executable, args=[str(SERVER), "--transport", "stdio"], env=env)
            async with stdio_client(params, errlog=stderr) as (read, write):
                async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=15)) as session:
                    stdio_result, stdio_schemas = await verify(session)

            process = await asyncio.create_subprocess_exec(
                sys.executable, str(SERVER), "--transport", "streamable-http", "--port", str(port),
                env=env, stdout=stderr, stderr=stderr,
            )
            base = f"http://127.0.0.1:{port}"
            async with httpx.AsyncClient(timeout=10) as client:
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
                rejected = await client.post(base + "/mcp", headers={"Host": "untrusted.example"}, json={})
                self.assertEqual(rejected.status_code, 421)
            self.assertTrue(any(p.get("q") == ["日本語"] and p.get("engines") == ["fixture"] and "categories" not in p for _, p in requests))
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
