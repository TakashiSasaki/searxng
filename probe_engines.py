"""Check each registered SearXNG engine with one bounded public search."""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx


def query_for(engine: dict) -> str:
    name = engine["name"]
    categories = set(engine.get("categories", []))
    examples = {
        "anaconda": "numpy", "arch linux wiki": "pacman", "ayo": "France",
        "bandcamp": "lofi", "bitbucket": "django", "destatis": "Bevölkerung",
        "devicons": "python", "dictzone": "en-de hello", "duden": "Haus",
        "erowid": "caffeine", "etymonline": "computer", "goodreads": "Dune",
        "habrahabr": "linux", "libretranslate": "en-ja hello", "lingva": "en-ja hello",
        "lobste.rs": "rust", "metacrawler": "linux", "mozhi": "en-ja hello",
        "mymemory translated": "en-ja hello", "naver videos": "자연", "niconico": "猫",
        "ollama": "llama", "pypi": "requests", "rubygems": "rails",
        "searchrockit": "linux", "sogou images": "风景", "tiger": "linux",
        "tineye": "https://upload.wikimedia.org/wikipedia/commons/9/97/The_Earth_seen_from_Apollo_17.jpg",
        "tonline": "Berlin", "tonline news": "Berlin", "tonline videos": "Berlin",
        "unobtanium": "linux", "vuhuv": "linux", "vuhuv images": "linux",
        "vuhuv videos": "linux", "woxikon.de synonyme": "Haus", "zoo search": "linux",
    }
    if name in examples:
        return examples[name]
    if name == "currency":
        return "1 USD to EUR"
    if name in {"wolframalpha"}:
        return "2+2"
    if name in {"jisho"}:
        return "日本語"
    if name == "national vulnerability database":
        return "CVE-2024-3094"
    if categories & {"weather", "map"}:
        return "Tokyo"
    if categories & {"dictionaries", "define", "translate"}:
        return "hello"
    if categories & {"music", "lyrics", "radio"}:
        return "jazz"
    if categories & {"movies"}:
        return "matrix"
    if categories & {"images", "stock images", "icons", "videos"}:
        return "nature"
    if categories & {"scientific publications", "science"}:
        return "quantum"
    if categories & {"news"}:
        return "technology"
    if categories & {"packages", "repos", "it", "software wikis", "cargo", "apps"}:
        return "python"
    if categories & {"books", "files"}:
        return "linux"
    return "Python"


async def probe(client: httpx.AsyncClient, engine: dict, base_url: str, timeout: float) -> dict:
    name = engine["name"]
    query = query_for(engine)
    started = time.monotonic()
    record = {
        "name": name,
        "categories": engine.get("categories", []),
        "default_enabled": engine.get("enabled", False),
        "query": query,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        # Omit categories: SearXNG otherwise also queries default category engines.
        response = await client.get(
            base_url.rstrip("/") + "/search",
            params={"q": query, "engines": name, "language": "en-US", "format": "json", "timeout_limit": timeout},
        )
        response.raise_for_status()
        payload = response.json()
        rows = payload.get("results", [])
        errors = payload.get("unresponsive_engines", [])
        attributed = [r for r in rows if name == r.get("engine") or name in r.get("engines", [])]
        record.update(
            result_count=len(rows),
            attributed_result_count=len(attributed),
            answer_count=len(payload.get("answers", [])),
            infobox_count=len(payload.get("infoboxes", [])),
            errors=errors,
            sample=[{"title": r.get("title"), "url": r.get("url")} for r in attributed[:2]],
        )
        if attributed:
            record["status"] = "results"
        elif rows:
            record["status"] = "unexpected_engine"
        elif errors or payload.get("error"):
            record["status"] = "upstream_error"
        elif record["answer_count"] or record["infobox_count"]:
            record["status"] = "answer"
        else:
            record["status"] = "empty"
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
        record.update(status="request_error", error=f"{type(exc).__name__}: {exc}")
    record["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return record


async def run(args: argparse.Namespace) -> None:
    async with httpx.AsyncClient(timeout=args.timeout + 10, follow_redirects=False) as client:
        response = await client.get(args.url.rstrip("/") + "/config")
        response.raise_for_status()
        config = response.json()
        engines = config["engines"]
        if args.engines:
            known = {e["name"] for e in engines}
            unknown = set(args.engines) - known
            if unknown:
                raise ValueError("Unknown engines: " + ", ".join(sorted(unknown)))
            engines = [e for e in engines if e["name"] in args.engines]
        queue = asyncio.Queue()
        for engine in engines:
            queue.put_nowait(engine)
        results = []
        counts = collections.Counter()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        journal = args.output.with_suffix(".jsonl")
        print(f"Probing {len(engines)} engines; concurrency={args.concurrency}; engine timeout={args.timeout:g}s.", flush=True)
        with journal.open("w") as stream:
            async def worker():
                while not queue.empty():
                    engine = queue.get_nowait()
                    record = await probe(client, engine, args.url, args.timeout)
                    results.append(record)
                    counts[record["status"]] += 1
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                    stream.flush()
                    if len(results) % 10 == 0 or len(results) == len(engines):
                        print(f"{len(results)}/{len(engines)}: {dict(counts)}; latest={engine['name']}", flush=True)
                    queue.task_done()
            await asyncio.gather(*(worker() for _ in range(args.concurrency)))
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "searxng_version": config.get("version"),
            "base_url": args.url,
            "engine_count": len(engines),
            "summary": dict(counts),
            "method": "One explicit-engine query per engine; language en-US; no categories parameter; single query outcomes are point-in-time observations, not guarantees.",
            "results": sorted(results, key=lambda r: r["name"]),
        }
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print("Saved:", args.output, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("SEARXNG_URL", "http://127.0.0.1:8081"))
    parser.add_argument("--engines", nargs="+")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=8)
    parser.add_argument("--output", type=Path, default=Path("logs/engine-probe.json"))
    args = parser.parse_args()
    if not 1 <= args.concurrency <= 8 or not 0 < args.timeout <= 30:
        parser.error("Use concurrency 1..8 and timeout 0..30 seconds.")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
