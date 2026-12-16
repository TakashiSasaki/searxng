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


if __name__ == "__main__":
    unittest.main()
