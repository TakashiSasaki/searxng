# SearXNG MCP bridge

This repository contains the Python MCP bridge, SearXNG cache integration,
configuration examples, and tests. SearXNG itself runs from the pinned official
container image extended by the Dockerfile; its upstream source is not vendored.

For this host, perform future development in `/data/searxng-mcp/main/` on branch
`main`. Follow `/data/AGENTS.md` and `/data/searxng-mcp/AGENTS.md` when they exist.
Manage worktrees with the shared `/data/searxng-mcp/.bare/` repository.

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
- GitHub repository: https://github.com/TakashiSasaki/searxng-mcp (private).
  The remote is named `github`; fetch only `refs/heads/main`.
- Keep the versioned skill in `skills/searxng-mcp/` synchronized with its
  installed copy at `/home/ubuntu/.codex/skills/searxng-mcp/` when editing it.
