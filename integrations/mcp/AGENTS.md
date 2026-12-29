# SearXNG MCP bridge

This directory contains the Python MCP bridge, SearXNG cache integration,
optional OAuth gateway, examples, and tests. The Dockerfile extends the
pinned official SearXNG image.

On the original host, use `/data/searxng/codex/local-enhancements/integrations/mcp`
on branch `codex/local-enhancements`. Follow `/data/AGENTS.md` and
`/data/searxng/AGENTS.md` when present. The shared repository is `/data/searxng/.bare/`.

- Keep secrets, actual tunnel profiles, query logs, cache databases, local
  snapshots, and `.venv/` out of Git. Public configuration must use placeholders
  for tunnel IDs and credential-file paths.
- Keep `searxng/settings.yml` free of API keys and credentials. The ignored
  `searxng/secret.env` supplies the local SearXNG secret.
- Preserve the Compose project name `searxng-mcp-local` and its existing named
  cache volume during deployment maintenance.
- Preserve STDIO as the default transport. STDOUT must contain only MCP messages.
- Verify Python changes with `.venv/bin/python -m unittest discover -s tests -v`
  and `.venv/bin/python -m pip check`. The README documents cache tests that run
  against the pinned SearXNG container's SQLite implementation.
- The active tunnel uses the `searxng` profile in the systemd user service
  `tunnel-client@searxng.service`. Check that its dispatcher is idle before a
  restart, and never start a second client for the same tunnel ID.
- GitHub repository: https://github.com/TakashiSasaki/searxng (public fork).
  The remote on this host is `github`. Fetch only the required branch.
- See `oauth/SETUP.md` and `oauth/tests/README.md` for the two HTTP paths.
  Keep tool definitions and behavior equivalent for the same permissions.
  Keep subject allowlists and identity provider state outside the repository.
- Keep the versioned skill in `skills/searxng-mcp/` synchronized with its
  installed copy at `/home/ubuntu/.codex/skills/searxng-mcp/` when editing it.
