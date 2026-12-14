"""Validate and print a real MCP search over STDIO or Streamable HTTP."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client


SEARCH_ERROR_META = "searxng.moukaeritai.work/error"
SEARCH_PROBE_META = "searxng.moukaeritai.work/probe"


@asynccontextmanager
async def connect(args: argparse.Namespace, env: dict[str, str]):
    if args.transport == "stdio":
        parameters = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).with_name("server.py").resolve()), "--transport", "stdio"],
            env=env,
        )
        async with stdio_client(parameters) as streams:
            yield streams
    else:
        async with httpx.AsyncClient(timeout=args.client_timeout) as client:
            async with streamable_http_client(args.mcp_url, http_client=client) as (read, write, _):
                yield read, write


async def run(args: argparse.Namespace) -> int:
    env = dict(os.environ)
    if args.url:
        env["SEARXNG_URL"] = args.url
    tool_name = "searxng_list_engines" if args.list_engines else "searxng_search"
    arguments = (
        {"name_contains": args.engine_filter}
        if args.list_engines
        else {
            "query": args.query,
            "categories": args.categories,
            "language": args.language,
            "time_range": args.time_range,
            "max_results": args.max_results,
            "engines": args.engines,
            "force_refresh": args.refresh,
            **({"organic_only": True} if args.organic_only else {}),
        }
    )
    print(f"UTC: {datetime.now(timezone.utc).isoformat()}", flush=True)
    if args.transport == "stdio":
        print(f"SEARXNG_URL: {env.get('SEARXNG_URL', 'http://localhost:8080')}", flush=True)
    else:
        print(f"MCP URL: {args.mcp_url}", flush=True)
    print(f"Tool: {tool_name}", flush=True)
    print("Request: " + json.dumps(arguments, ensure_ascii=False), flush=True)
    async with connect(args, env) as (read, write):
        async with ClientSession(
            read, write, read_timeout_seconds=timedelta(seconds=args.client_timeout)
        ) as session:
            initialized = await session.initialize()
            print(f"MCP server: {initialized.serverInfo.name} {initialized.serverInfo.version}", flush=True)
            tools = await session.list_tools()
            if not any(tool.name == tool_name for tool in tools.tools):
                raise RuntimeError(f"{tool_name} was not registered.")
            response = await session.call_tool(tool_name, arguments, meta={SEARCH_PROBE_META: True} if args.probe else None)
            print(f"MCP isError={str(response.isError).lower()} structuredContent={response.structuredContent is not None}", flush=True)
            if response.isError:
                details = (response.meta or {}).get(SEARCH_ERROR_META)
                if details is not None:
                    print(json.dumps(details, ensure_ascii=False, indent=2), flush=True)
                messages = "\n".join(
                    block.text for block in response.content if block.type == "text"
                )
                print(messages, flush=True)
                return 1
            structured = response.structuredContent
            if not isinstance(structured, dict) or not isinstance(structured.get("result"), list):
                raise RuntimeError("Expected structuredContent.result to be a list.")
            results = structured["result"]
            if not args.list_engines:
                if len(response.content) != 1 or response.content[0].type != "text":
                    raise RuntimeError("Expected one JSON text block for a successful search.")
                if json.loads(response.content[0].text) != structured:
                    raise RuntimeError("Structured search output and JSON text differ.")
            if not args.list_engines and len(results) > args.max_results:
                raise RuntimeError("Response exceeded max_results.")
            for row in results:
                for key in (("name", "shortcut") if args.list_engines else ("title", "url", "content", "engine")):
                    if not isinstance(row.get(key), str):
                        raise RuntimeError(f"Missing or invalid result field: {key}")
            print(json.dumps(structured, ensure_ascii=False, indent=2), flush=True)
            if args.require_results and not results:
                print("FAIL: --require-results was set but the search had no matches.", flush=True)
                return 1
            kind = "engine listing" if args.list_engines else "search"
            label = "STDIO" if args.transport == "stdio" else "HTTP"
            print(f"PASS: MCP {label} {kind} returned {len(results)} result(s).", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--mcp-url", default="http://127.0.0.1:8781/mcp", help="Streamable HTTP MCP endpoint.")
    parser.add_argument("--query", default="SearXNG MCP")
    parser.add_argument("--url", help="Override SEARXNG_URL for this test.")
    parser.add_argument("--categories", nargs="+", default=["general"])
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--engines", nargs="+", help="Search only these exact engine names.")
    selection.add_argument("--list-engines", action="store_true", help="List registered search engines.")
    parser.add_argument("--engine-filter", help="Filter --list-engines by a part of the engine name.")
    parser.add_argument("--refresh", action="store_true", help="Refresh search results without using a saved response.")
    parser.add_argument("--organic-only", action="store_true", help="Exclude direct answers and infoboxes.")
    parser.add_argument("--probe", action="store_true", help="Tag search calls as operational probes in server logs.")
    parser.add_argument("--language", default="ja-JP")
    parser.add_argument("--time-range", choices=["day", "week", "month", "year"])
    parser.add_argument("--max-results", type=int, default=5)
    parser.add_argument("--client-timeout", type=float, default=60)
    parser.add_argument("--require-results", action="store_true")
    args = parser.parse_args()
    if not math.isfinite(args.client_timeout) or args.client_timeout <= 0:
        parser.error("--client-timeout must be finite and positive")
    if not 1 <= args.max_results <= 50:
        parser.error("--max-results must be between 1 and 50")
    if args.engine_filter and not args.list_engines:
        parser.error("--engine-filter requires --list-engines")
    if args.probe and args.list_engines:
        parser.error("--probe applies to search calls")
    if args.transport == "http" and args.url:
        parser.error("--url configures the STDIO child; configure SEARXNG_URL on the HTTP server instead")
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
