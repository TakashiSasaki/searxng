import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]


class NativeMCPDeployRecipeTests(unittest.TestCase):
    def test_recipe_is_scoped_to_searxng_http_and_its_stdio_profile(self):
        recipe_path = ROOT / "deploy" / "native-mcp" / "service.json"
        recipe = json.loads(recipe_path.read_text())

        self.assertEqual(recipe["name"], "searxng-mcp-http")
        self.assertEqual(recipe["unit"], "searxng-mcp-http.service")
        self.assertEqual(recipe["health"], "http://127.0.0.1:8781/healthz")
        self.assertEqual(recipe["stdio_profile"], "searxng")
        self.assertEqual(recipe["working_directory"], "@APP@/integrations/mcp")
        self.assertEqual(recipe["command"][0], "@APP@/integrations/mcp/run.sh")
        self.assertEqual(recipe["environment"], [
            "SEARXNG_URL=http://127.0.0.1:8081",
            "PYTHONUNBUFFERED=1",
        ])

        pattern = re.compile(recipe["stdio_pattern"])
        legacy_entry = '      command: "/home/ubuntu/.local/share/mcp-deploy/releases/old/searxng/run.sh"'
        active_entry = '      command: "/home/ubuntu/.local/share/service-rootfs/releases/searxng-mcp-http/current/app/integrations/mcp/run.sh"'
        self.assertRegex(legacy_entry, pattern)
        self.assertRegex(active_entry, pattern)
        self.assertEqual(recipe["stdio_entry"], '      command: "@APP@/integrations/mcp/run.sh"')
        self.assertTrue((REPO_ROOT / recipe["build"]).is_file())


if __name__ == "__main__":
    unittest.main()