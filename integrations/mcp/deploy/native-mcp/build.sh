#!/usr/bin/env bash
# Build a pinned, standalone SearXNG MCP HTTP/STDIO release.
set -euo pipefail
umask 077

revision=${ROOTFS_REVISION:?A staged Git revision is required}
[[ $revision =~ ^[0-9a-f]{40}$ ]]
unset PYTHONPATH PYTHONHOME
export PYTHONDONTWRITEBYTECODE=1
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_NO_CACHE_DIR=1
export TMPDIR=${TMPDIR:-/home/ubuntu/.hermes/cache/scratch}

app="$PWD/integrations/mcp"
/usr/bin/python3 -m venv "$app/.venv"
python="$app/.venv/bin/python"
"$python" -m pip install -r "$app/requirements.lock"
"$python" -m pip check

"$python" - "$app" "$revision" <<'PY'
from pathlib import Path
import re
import sys

app = Path(sys.argv[1])
revision = sys.argv[2]
version_source = (app / "version.py").read_text()
match = re.search(r'^BASE = "([^"]+)"$', version_source, re.M)
if match is None:
    raise SystemExit("Could not resolve the SearXNG MCP base version")
version = f"{match.group(1)}+local.{revision[:12]}"
(app / "build-version.txt").write_text(version + "\n")
PY

(
    cd "$app"
    "$python" -m unittest discover -s tests -v
    "$python" - "$revision" <<'PY'
import sys
import version

expected = f"{version.BASE}+local.{sys.argv[1][:12]}"
actual = version.version()
if actual != expected:
    raise SystemExit(f"Expected build version {expected}, got {actual}")
print("Build version:", actual)
PY
)
