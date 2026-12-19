import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


class CooldownRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        server._reset_engine_cooldowns()
        server.mcp.engine_catalog = None

    def tearDown(self) -> None:
        server._reset_engine_cooldowns()
        server.mcp.engine_catalog = None

    async def test_rate_limited_engine_is_cooled_down_and_skipped(self) -> None:
        catalog = [
            server.SearchEngine(
                name="bing", categories=["general"], enabled_by_default=True,
                shortcut="bi", language_support=True, time_range_support=True,
            ),
            server.SearchEngine(
                name="brave", categories=["general"], enabled_by_default=True,
                shortcut="br", language_support=True, time_range_support=True,
            ),
            server.SearchEngine(
                name="duckduckgo web", categories=["general"], enabled_by_default=True,
                shortcut="ddgw", language_support=True, time_range_support=True,
            ),
        ]
        calls: list[dict] = []

        async def fake_request_json(path: str, params: dict, force_refresh: bool = False) -> dict:
            calls.append(dict(params))
            if len(calls) == 1:
                return {
                    "results": [
                        {"title": "Result", "url": "https://example.com", "content": "ok", "engine": "bing"}
                    ],
                    "unresponsive_engines": [["duckduckgo web", "Suspended: too many requests"]],
                }
            return {
                "results": [
                    {"title": "Result 2", "url": "https://example.org", "content": "ok", "engine": "bing"}
                ],
                "unresponsive_engines": [],
            }

        with (
            patch.object(server, "searxng_list_engines", new=AsyncMock(return_value=catalog)),
            patch.object(server, "request_json", side_effect=fake_request_json),
        ):
            # 1. Japanese search populates cooldown for duckduckgo web
            res1 = await server.searxng_search("日本語テスト", language="ja")
            self.assertEqual(res1.search_info.outcome, "partial")
            self.assertIn("duckduckgo web", server._active_cooldown_engines())

            # 2. Subsequent Japanese search skips duckduckgo web
            res2 = await server.searxng_search("日本語テスト2", language="ja")
            self.assertEqual(res2.search_info.selection_mode, "japanese_web_profile")
            self.assertNotIn("duckduckgo web", calls[1]["engines"].split(","))
            self.assertTrue(any("cooldown" in w.lower() for w in res2.search_info.warnings))

            # 3. Cached catalog also enables healthy_fallback for English search
            ec = server.EngineCatalog()
            ec.engines = catalog
            ec.expires_at = server.monotonic() + 60.0
            server.mcp.engine_catalog = ec
            res3 = await server.searxng_search("nginx cve", language="en")
            self.assertEqual(res3.search_info.selection_mode, "healthy_fallback")
            self.assertNotIn("duckduckgo web", calls[2]["engines"].split(","))

    def test_failure_streak_escalates_after_cooldown_expires(self) -> None:
        now = 1000.0
        expected_durations = [60.0, 120.0, 240.0, 480.0]

        for expected in expected_durations:
            with self.subTest(expected_duration=expected):
                duration = server._record_engine_cooldown("duckduckgo web", now=now)
                self.assertEqual(duration, expected)
                now += duration
                self.assertNotIn("duckduckgo web", server._active_cooldown_engines(now=now))
                now += 1.0

    def test_failure_streak_resets_after_quiet_window_without_pruning(self) -> None:
        first = server._record_engine_cooldown("duckduckgo web", now=1000.0)
        self.assertEqual(first, 60.0)

        second = server._record_engine_cooldown(
            "duckduckgo web", now=1000.0 + server._COOLDOWN_STREAK_RESET_SECONDS + 1.0
        )
        self.assertEqual(second, 60.0)

    def test_backoff_caps_at_fifteen_minutes(self) -> None:
        now = 2000.0
        durations = []

        for _ in range(6):
            duration = server._record_engine_cooldown("duckduckgo web", now=now)
            durations.append(duration)
            now += duration + 1.0

        self.assertEqual(durations, [60.0, 120.0, 240.0, 480.0, 900.0, 900.0])

    async def test_only_one_request_probes_an_expired_engine_at_a_time(self) -> None:
        catalog = [
            server.SearchEngine(
                name=name, categories=["general"], enabled_by_default=True,
                shortcut=name[:2], language_support=True, time_range_support=True,
            )
            for name in ("bing", "brave", "duckduckgo web", "yahoo")
        ]
        now = server.monotonic()
        server._record_engine_cooldown("duckduckgo web", now=now - 61.0)
        calls: list[dict] = []
        first_started = asyncio.Event()
        second_started = asyncio.Event()
        release_first = asyncio.Event()

        async def fake_request_json(path: str, params: dict, force_refresh: bool = False) -> dict:
            calls.append(dict(params))
            if len(calls) == 1:
                first_started.set()
                await release_first.wait()
            else:
                second_started.set()
            return {
                "results": [
                    {"title": "Result", "url": "https://example.com", "content": "ok", "engine": "bing"}
                ],
                "unresponsive_engines": [],
            }

        with (
            patch.object(server, "searxng_list_engines", new=AsyncMock(return_value=catalog)),
            patch.object(server, "request_json", side_effect=fake_request_json),
        ):
            first_trace = server.SearchTrace()
            token = server.SEARCH_TRACE.set(first_trace)
            first = asyncio.create_task(server.searxng_search("日本語 one", language="ja"))
            server.SEARCH_TRACE.reset(token)
            await asyncio.wait_for(first_started.wait(), timeout=1)
            second_trace = server.SearchTrace()
            token = server.SEARCH_TRACE.set(second_trace)
            second = asyncio.create_task(server.searxng_search("日本語 two", language="ja"))
            server.SEARCH_TRACE.reset(token)
            await asyncio.wait_for(second_started.wait(), timeout=1)
            release_first.set()
            await asyncio.gather(first, second)

        self.assertIn("duckduckgo web", calls[0]["engines"].split(","))
        self.assertNotIn("duckduckgo web", calls[1]["engines"].split(","))
        self.assertEqual(first_trace.cooldown_probe_engines, ["duckduckgo web"])
        self.assertEqual(second_trace.cooldown_skipped_engines, ["duckduckgo web"])

    async def test_search_log_records_cooldown_skips_without_query_data(self) -> None:
        catalog = [
            server.SearchEngine(
                name=name, categories=["general"], enabled_by_default=True,
                shortcut=name[:2], language_support=True, time_range_support=True,
            )
            for name in ("bing", "brave", "duckduckgo web", "yahoo")
        ]

        async def fake_request_json(path: str, params: dict, force_refresh: bool = False) -> dict:
            return {
                "results": [
                    {"title": "Result", "url": "https://example.com", "content": "ok", "engine": "bing"}
                ],
                "unresponsive_engines": [],
            }

        server._record_engine_cooldown("duckduckgo web")
        with (
            patch.object(server, "searxng_list_engines", new=AsyncMock(return_value=catalog)),
            patch.object(server, "request_json", side_effect=fake_request_json),
            patch.object(server.ACCESS_LOG, "info") as access_log,
        ):
            response = await server.mcp.call_tool(
                "searxng_search", {"query": "日本語 secret-free fixture", "language": "ja"}
            )

        events = [json.loads(call.args[0]) for call in access_log.call_args_list]
        completed = next(event for event in events if event.get("event") == "search_completed")
        self.assertEqual(completed["cooldown_skipped_engines"], ["duckduckgo web"])
        self.assertEqual(completed["cooldown_probe_engines"], [])
        self.assertEqual(completed["cooldown_applied_seconds"], {})
        self.assertNotIn("query", completed)

    async def test_search_log_records_applied_cooldown_duration(self) -> None:
        catalog = [
            server.SearchEngine(
                name=name, categories=["general"], enabled_by_default=True,
                shortcut=name[:2], language_support=True, time_range_support=True,
            )
            for name in ("bing", "brave", "duckduckgo web", "yahoo")
        ]

        async def fake_request_json(path: str, params: dict, force_refresh: bool = False) -> dict:
            return {
                "results": [
                    {"title": "Result", "url": "https://example.com", "content": "ok", "engine": "bing"}
                ],
                "unresponsive_engines": [["duckduckgo web", "Suspended: too many requests"]],
            }

        with (
            patch.object(server, "searxng_list_engines", new=AsyncMock(return_value=catalog)),
            patch.object(server, "request_json", side_effect=fake_request_json),
            patch.object(server.ACCESS_LOG, "info") as access_log,
        ):
            response = await server.mcp.call_tool(
                "searxng_search", {"query": "日本語 rate-limit fixture", "language": "ja"}
            )

        events = [json.loads(call.args[0]) for call in access_log.call_args_list]
        completed = next(event for event in events if event.get("event") == "search_completed")
        self.assertEqual(completed["cooldown_applied_seconds"], {"duckduckgo web": 60.0})
        self.assertNotIn("query", completed)


if __name__ == "__main__":
    unittest.main()
