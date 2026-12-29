"""Check the standalone build context against the engine in the fork."""
import shutil
import subprocess
import unittest
from pathlib import Path

MCP = Path(__file__).resolve().parents[1]
ROOT = MCP.parents[1]
ENGINE = Path("searx/engines/duckduckgo_web.py")
PATCH = MCP / "native_cache/duckduckgo_web.patch"


class DockerEngineTests(unittest.TestCase):
    def test_image_applies_patch_before_dropping_cached_bytecode(self):
        recipe = (MCP / "Dockerfile").read_text()
        self.assertLess(
            recipe.index("patch -p1 < /opt/searxng-cache/duckduckgo_web.patch"),
            recipe.index("rm -f searx/engines/__pycache__/duckduckgo_web.*.pyc"),
        )

    @unittest.skipUnless((ROOT / ENGINE).is_file() and shutil.which("git"),
                         "requires the full SearXNG source tree and Git")
    def test_patch_tracks_current_engine_even_in_a_shallow_clone(self):
        target = subprocess.check_output(
            ["git", "hash-object", "--no-filters", str(ROOT / ENGINE)], text=True,
        ).strip()
        self.assertIn(f"..{target} 100644\n", PATCH.read_text(),
                      "Regenerate the image patch as described in integrations/mcp/README.md")
        subprocess.run(
            ["git", "apply", "--reverse", "--check", str(PATCH)], cwd=ROOT, check=True,
        )
