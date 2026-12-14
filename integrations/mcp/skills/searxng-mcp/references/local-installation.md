# Local SearXNG deployment

Initial deployment recorded 2026-10-31; retention policy updated 2026-11-03.
Recheck live state before relying on these observations.

| Item | Location / observed value |
| --- | --- |
| Development | `/data/searxng/codex/local-enhancements/integrations/mcp`, branch `codex/local-enhancements` |
| Shared Git | `/data/searxng/.bare` |
| Placement rules | `/data/AGENTS.md`, `/data/searxng/AGENTS.md` |
| Launcher | `/data/searxng/codex/local-enhancements/integrations/mcp/run.sh` |
| Dependencies | `requirements.txt`, local `.venv/` |
| Backend | `http://127.0.0.1:8081` |
| Optional HTTP MCP | `http://127.0.0.1:8781/mcp` |
| Compose project | `searxng-mcp-local` |
| Cache volume | `searxng-mcp-local_searxng-data` |
| User service | `tunnel-client@searxng.service` |
| Private profile | `~/.config/tunnel-client/searxng.yaml` |
| Health URL file | `~/.local/state/tunnel-client/health/searxng.url` |
| Tunnel log | `~/.local/state/tunnel-client/logs/searxng.log` |

Read the intended tunnel ID/secret-file reference from the private profile when
needed, without printing credentials. Other `agy`, `hermes` and `opencode`
profiles serve different services. The old Documents path is a compatibility
symlink. All future work belongs in the canonical `/data` worktree.

The public fork repository is `https://github.com/TakashiSasaki/searxng`
(superseding the archived `TakashiSasaki/searxng-mcp` repository),
using remote `github` and fetch scope `refs/heads/master` and `refs/heads/codex/*`.
The versioned skill is `integrations/mcp/skills/searxng-mcp/` in that repository;
synchronize it with the installed copy.
Ordinary local maintenance does not itself authorize a push. Preserve ignored
secrets/logs and use placeholders in examples.

ARM64 Docker/Compose were preinstalled from Docker's apt repo. Existing Infisical
occupied 8080, hence SearXNG uses 8081; do not stop it or reinstall Docker during
routine maintenance. Module default is localhost:8080; `run.sh` defaults
`SEARXNG_URL` to 127.0.0.1:8081 unless already set.

## Native SQLite integration

`Dockerfile` extends the pinned upstream image with `native_cache/`. It retains
upstream setup/certificate handling and changes the final WSGI entrypoint using
a guarded replacement. A changed upstream entrypoint needs review.

`cached_app.py` connects `searx.enginelib.ENGINES_CACHE` to the SQLite
store before importing the web app, then installs full-query hooks. Cache identity
includes a settings-content hash: unchanged settings at new host paths retain
that identity, while settings edits can invalidate previous search keys.
`RetainedCache` in `native_cache/cache_runtime.py` extends the native SQLite
implementation to support permanent search responses and retention of expired
engine state.

DB: `/var/cache/searxng/persistent-cache/cache.sqlite` in the named volume.
Configuration: `searxng/cache.yml`, mounted at `/etc/searxng/cache.yml`.

| Setting | Observed value |
| --- | ---: |
| `search_ttl_seconds` | `null` (no expiry) |
| `news_ttl_seconds` | `null` (no expiry) |
| `weather_ttl_seconds` | `null` (no expiry) |
| `empty_ttl_seconds` | `null` (no expiry) |
| `retain_expired_entries` | `true` |
| `engine_default_ttl_seconds` | 604800 |
| `maintenance_seconds` | 300 |

The user explicitly requested no expiry and no automatic deletion on this host.
Query TTL `null` means permanent; zero disables that class. `DEFAULTS` retains
finite TTLs for compatibility, so inspect effective YAML/API policy rather than
inferring the active policy from those constants. Engine deadlines still cause
renewal, but retention mode skips maintenance even when forced. Engine-default
TTL and maintenance interval remain positive; engine-specific TTLs can override
the engine default. Restart the backend after config edits and rebuild after code
edits. Avoid `docker compose down -v` when retaining data.

Permanent search responses use SQL `expire IS NULL`; their stored payload still
contains the original `fetched_at`. Adopting permanent query TTLs converts saved
search deadlines to NULL without rewriting the payload/retrieval time. Finite
request policies continue to check payload age, so later finite policies can be
restored without discarding the database. Changing TTL policy cannot recover
responses that were already deleted before the change.

For routine inspection, use the read-only statistics endpoint described below.
The administrative CLI initializes the native cache and can migrate saved search
deadlines, so it is not the read-only inspection path:

```sh
sudo docker compose exec -T searxng /usr/local/searxng/.venv/bin/python \
  /opt/searxng-cache/cache_admin.py status
```

`clear-searches` explicitly deletes search data; it is not routine inspection.
`maintenance` skips cleanup in the current retention mode. `total_size_limit`
remains null as requested.
JSON `_cache`, HTTP `X-SearXNG-Cache`/`Age`, and MCP
`cache_status`/`retrieved_at` expose reuse and original retrieval time.

## Retention policy checks

The operator's current policy is represented by these YAML values, not by a
very large finite TTL or by zero:

```yaml
search_ttl_seconds: null
news_ttl_seconds: null
weather_ttl_seconds: null
empty_ttl_seconds: null
retain_expired_entries: true
```

The two controls have distinct roles: nullable query TTLs make search responses
permanent; `retain_expired_entries` suppresses native automatic deletion,
including engine-state cleanup. Keep engine renewal deadlines working so expired
tokens/bootstrap values can be refreshed without deleting their saved rows.
This policy belongs to this deployment, not to every cache on the host.

After an authorized change, inspect the running backend without issuing searches:

```sh
curl -fsS http://127.0.0.1:8081/api/cache-stats
```

Confirm all four query TTLs are JSON `null` and `policy.retain_expired_entries`
is `true`. The positive engine renewal/maintenance numbers do not mean that
automatic deletion is enabled. Compare the effective API policy with the YAML
after restarting/recreating the backend; a running worker retains its old
configuration until then.

For code changes, retain regression coverage for adopting old search rows without
changing payloads or retrieval times, NULL versus zero semantics, engine renewal
without deletion, failed-refresh preservation, and finite-TTL compatibility.
When validating live persistence, compare the same query's `HIT`, null
`ttl_seconds`, and unchanged `fetched_at` before/after restart. A health check or
an unchanged database filename alone does not establish preserved cache results.
Keep private snapshots and query evidence outside Git; never clear the cache or
enable maintenance merely to simplify this verification.

## Live homepage statistics

Added and verified on 2026-11-03:

- Homepage: `https://searxng.moukaeritai.work/`, sourced from
  `integrations/mcp/web/index.html` (deployed under `~/.local/share/mcp-deploy/releases/`).
- `GET /api/cache-stats` is registered on the existing **SearXNG Flask backend**
  by `native_cache/cached_app.py`; aggregation lives in
  `native_cache/cache_stats.py`. Caddy proxies this public path to
  `127.0.0.1:8081`, independently of the restricted MCP routes on port 8781.
- The read-only endpoint counts saved records in search-response and engine-state
  tables, using one snapshot. It reports unexpired, expired, permanent, and invalid-expiry
  counts, serialized value bytes, and DB/WAL/SHM file sizes. Native `properties`
  metadata is excluded. It does not load cached values, return query text/keys,
  expose local paths, run searches, or trigger maintenance/checkpoints.
- Prefer this endpoint for routine aggregate inspection. Unlike the endpoint,
  `cache_admin.py status` initializes the native cache before reporting it.
- A record's SQLite expiry alone does not guarantee a query hit: request
  parameters, settings identity, and the current TTL can also prevent reuse.
  Serialized byte counts are distinct from JSON bytes and physical file lengths.
- The page fetches fresh statistics immediately, every 10 seconds while visible,
  on returning to the tab, and on manual refresh. HTML/API use `no-store`.
  HTTP 503 marks previous data as stale; it must not fabricate zero records.
- `permanent_entries` counts search rows with NULL deadlines, and is a subset of
  `unexpired_entries`. NULL deadlines in engine/unknown contexts remain invalid.
  The page displays `null` query TTLs as 期限なし and retention mode as 自動削除：停止.

Container updates retain the Compose project and cache volume. Build with
`--build-arg SOURCE_REVISION=<short-sha>[.dirty]`; the custom integration version
is exposed in startup logs and `work.moukaeritai.searxng-cache.*` image labels,
preserving the upstream image labels. An unspecified revision is `archive`.
The current base is `2026.12.4-e734a72f5`, pinned by digest. Brave Web is
disabled by default. `SEARXNG_CONTACT_URL` in the ignored environment file
supplies the approved operator contact required by Wikipedia, Wikidata, and
OpenStreetMap. Keep the search cache secret when switching images. The
`previous_settings_tags` list makes saved responses from named prior settings
readable with their original retrieval time.

API source changes require rebuilding/recreating the backend; static HTML is
served directly from the worktree. Keep the host's all-port
Fail2Ban policy and operator ISP exemptions when diagnosing access failures.

The 2026-11-03 verification passed 24 adapter tests and 21 native/cache-statistics
tests, plus browser automatic/manual refresh, stale-data recovery, mobile/dark
layouts, an external live page fetch, and MCP initialization/engine catalog access.
These counts are historical. Evidence and the private Caddy rollback copy are in
`/home/ubuntu/Documents/Codex/2026-10-31-tunnel-connect-chatgpt/test-results/searxng-cache-page/`
and the owning checkout's ignored `logs/cache-page/`.

The no-expiry update passed 24 adapter tests and 30 native/statistics tests,
including fake-clock reuse after 100 years, reopening the cache, adoption of old
search responses, retained expired engine state, failed-refresh preservation,
and reverting to finite TTLs. A live query also retained its original retrieval
time on a cache hit after a backend restart. Local evidence and the private
pre-change SQLite backup are under the owning checkout's `logs/no-expiry/`.

## Checks and evidence

The research-usability update returns search results in one text JSON block,
with the same structured `result` array and additional `search_info`: requested,
returned and backend candidate counts, selection mode, selected/observed engines,
upstream failures, cache provenance and shortfall warnings. Verify all rows in
content[0] as well as structuredContent; ten text blocks previously held ten rows,
so a client reading the first block alone could miss the others. That is a
serialization risk, not proof of a particular Gemini client's behavior.

Implicit Japanese general searches prefer currently enabled bing/brave/
duckduckgo/yahoo from the live catalog. Explicit engines, category searches,
translation syntax and query shortcuts retain control. Discovery has a bounded
deadline and category fallback; registration/enabled state is not a guarantee of
availability. max_results is a cap, not a minimum. Preserve cached sparse results;
force_refresh is an explicit refresh rather than TTL cleanup. No backend rebuild
is needed for this adapter change. Reload both the HTTP adapter and the owning
STDIO tunnel when idle, keeping one poller and the named SQLite volume.
The adapter now reports the pinned backend version plus .local.<commit> in
initialize, healthz and startup stderr.

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m pip check
.venv/bin/python test_client.py --url http://127.0.0.1:8081 \
  --query searxng --engines github --language all --max-results 3 --require-results
```

The initial deployment passed 24 MCP tests and 16 cache tests; later no-expiry
evidence is recorded above. README documents current cache tests against the real
SearXNG SQLite implementation inside the pinned image and HTTP checks. Use the
current suite instead of treating historical counts as a permanent target.

`engine-catalog.csv/json` recorded 352 definitions, 329 loaded/selectable and 198
enabled after successful probes. Remote availability can change.

Direct STDIO/HTTP searches and both local relay modes worked. Cache hits retained
original timestamps across container recreation and the `/data` move. The user
confirmed ChatGPT Bing/arXiv searches. Health independently showed MCP
initialization and 26 cloud response acceptances; these include protocol traffic,
not 26 searches. Dispatcher failures were also recorded. Each named engine's
success is user-reported; the shared conversation body was inaccessible.

Local ignored evidence: `logs/tunnel-cloud-acceptance.json`,
`logs/migration-final-verification.json` and other `logs/` files.
