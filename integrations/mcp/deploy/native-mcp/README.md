# SearXNG MCP isolated native release

This host-specific recipe depends on a separate release driver. For a new
installation, follow the [standalone MCP and OAuth guide](../../oauth/SETUP.md).

This recipe stages only the SearXNG MCP HTTP adapter and its STDIO tunnel entry.
It does not rebuild the SearXNG container, change Caddy routes, or modify the
persistent SearXNG cache/secret. The existing `searxng` tunnel profile remains
systemd-owned and is restarted by the shared release helper only after its
dispatcher is idle.

From a clean, committed `codex/local-enhancements` worktree:

```sh
umask 077
env -u PYTHONPATH -u PYTHONHOME /usr/bin/python3 \
  /data/crawl4ai/codex/local-enhancements/integrations/mcp/deploy/rootfs/service.py \
  stage "$PWD" integrations/mcp/deploy/native-mcp --revision "$(git rev-parse HEAD)"
```

Verify `source-revision.txt`, `ready.json`, the generated local version, unit
dependencies, and a known-cached MCP search with `--refresh` omitted before
activating the staged release. Keep the previous release and cache intact for
rollback.
