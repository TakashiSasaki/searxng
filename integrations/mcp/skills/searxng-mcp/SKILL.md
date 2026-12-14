---
name: searxng-mcp
description: Inspect SearXNG cache usage and homepage statistics, or maintain this deployment's permanent query caching, engine renewal, Docker service, and MCP bridge.
---

# SearXNG MCP

The versioned copy of this skill is in
`/data/searxng/codex/local-enhancements/integrations/mcp/skills/searxng-mcp/`. Keep it synchronized with the
installed copy when editing this deployment's skill.

Read [local-installation.md](references/local-installation.md) for source/runtime
paths and cache design. Inspect current code before changes; dated versions,
engine counts and test counts are observations, not permanent requirements.

For recurring cache usage questions or homepage changes, use the
[live statistics guidance](references/local-installation.md#live-homepage-statistics).
Fetch a fresh aggregate; saved record counts differ from links in search results,
and expiration counts differ from guaranteed reusable query results.

## Distinguish backend and MCP

The inspected SearXNG 2026.10.30 source/image had search HTTP APIs without a
built-in MCP server; source installation did not add MCP. This deployment uses
Docker SearXNG plus a Python adapter. Recheck future upstream releases instead
of treating this as a permanent absence.

Reuse the adapter and pinned image. For cloud MCP access use the installed
`secure-mcp-tunnel` skill; do not duplicate its poller or
add a public MCP listener as a substitute for the existing STDIO tunnel.

## Search selection and failures

Discover exact engine names via `searxng_list_engines` or `/config`. Loaded,
enabled-by-default and observed-working are different states. For explicit
engine selection omit upstream categories, otherwise category defaults can also
be queried. Preserve MCP compatibility while translating the arguments.

Enable JSON in SearXNG `search.formats`; missing JSON support can cause 403.
Inspect content and engine failures as well as HTTP status. Preserve `answers`
and `infoboxes` for translation, weather and knowledge tools, not just `results`.

Do not enable engines blindly: keys, Tor, extra backends, proof-of-work and
CAPTCHAs affect usability. Use stored catalogs and targeted probes. A full audit
makes hundreds of requests and is not a routine smoke test. Zero results alone
do not prove an engine is broken.

## Cache semantics and data

Native `EngineCache`/`ExpireCacheSQLite` supplies storage/expiry; full-query reuse
in this deployment is added by Flask hooks using that implementation. Cache the
whole JSON page; apply MCP `max_results` at return time. Distinguish engine-state
cache from complete search-response caching.

The user's current policy (2026-11-03) is **search responses without expiry and
no automatic cache deletion**. The host YAML uses `null` for all query TTLs and
`retain_expired_entries: true`. Native engine deadlines still control renewal,
but expired engine rows remain stored. Do not re-enable automatic cleanup to
reduce storage. Finite TTLs remain supported for a later explicit policy change;
zero disables a query class rather than making it permanent.

For configuration and effective-policy verification, follow
[retention policy checks](references/local-installation.md#retention-policy-checks).
Inspect the running API's policy after deployment; editing YAML alone does not
update the configuration already loaded by the backend.

Retain original retrieval timestamps/cache status. `force_refresh` bypasses and
updates the stored response; a failed refresh preserves the previous response.
HTTP/malformed responses and empty results with engine failures are not cached;
cookies/authorization/no-store
requests bypass shared query caching.

The user deferred a total disk-capacity cap. Do not implement one incidentally
or equate TTL cleanup/per-entry limits with a total cap. SQLite may reuse freed
pages without its file shrinking.

During relocation retain the Compose project and existing volume. Recreate the
service for new bind paths; restart alone does not change mounts. Rebuild host
venvs at the new path. Compare hashes/modes and preserve ignored secrets/logs
before removing a verified old copy. Follow `/data/AGENTS.md` for Git layout.

Run relevant current checks. To verify cache survival, compare a real query's
`HIT` and original retrieval time before/after restart or relocation. Container
health alone does not prove data preservation. Exclude query logs, actual tunnel
IDs, secret files and runtime state from Git.
