# Research usability improvements, 2026-11-04

Baseline: backend 2026.10.30+ffa88e3ba, adapter baebf00. The three reported
queries currently have 136–163 cached backend results. Direct HTTP MCP and the
connected plugin both return ten results, distributed over ten text blocks.
This does not establish what Gemini consumed in the reported session.

1. Return one text block containing the entire result list and structured
   search_info. Preserve the structured result key and row fields. Report
   requested/returned/backend counts, selected/observed engines, failures, cache
   provenance and shortfall warnings. max_results remains an upper bound.
2. Prefer enabled broad web engines for implicit Japanese general searches:
   bing, brave, duckduckgo and yahoo, filtered against the current catalog.
   A targeted live probe returned 37 results without failures. Preserve explicit
   engines, category searches and translation syntax; retain category fallback
   if discovery/profile engines are unavailable. Do not enable blocked engines
   or promise a minimum number of matches.
3. Test partial results, failing engines, one-block serialization, routing and
   HTTP/STDIO parity. Preserve permanent SQLite query caching, original times,
   the backend settings/volume and the existing tunnel. Refresh adapter processes
   only when idle, then verify counts and cache reuse. Commit tested changes.

Implementation qualification: 28 tests passed, including ten results in a
single text block and HTTP/STDIO parity. pip check and skill validation passed.
The candidate against the real backend returned 10 of 37 results through the
Japanese profile, with no engine failures and the original cached retrieval
time unchanged. Private evidence is under logs/research-usability/. No backend
settings, SQLite policy or volume migration is needed.

Copyright (c) 2026 佐々木隆志 (Takashi Sasaki) <takashi316@gmail.com> (https://x.com/TakashiSasaki)
