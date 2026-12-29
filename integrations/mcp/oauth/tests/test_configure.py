"""Portable configuration tests. No second repository or network needed."""
import importlib.util
import json
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("configure", ROOT / "configure.py")
configure = importlib.util.module_from_spec(spec)
spec.loader.exec_module(configure)


class ConfigureTests(unittest.TestCase):
    def test_validation(self):
        for host in ("id", "foo.", ".example.org", "-host.example.org", "a.a-.org",
                     "127.0.0.1", "host.example.org:443", "https://test.example.org",
                     "host.example.org/", "site.test\nbad", "a" * 64 + ".org"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                configure.check_host(host)
        for args in (("a.org", "a.org", "caddy", "Auth"), ("a.org", "b.org", "a\nb", "Auth"),
                     ("a.org", "b.org", "caddy", "Auth'"), ("a.org", "b.org", "caddy", "<tag>")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                configure.plan(None, None, *args)

    def test_two_trees_preflight_and_idempotence(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        base = Path(work.name).resolve()
        pocket = base / "pocket"
        mcp = base / "mcp"
        (pocket / "branding").mkdir(parents=True)
        auth = configure.AUTH_SAMPLE
        files = {
            "pocket-id.env": f"APP_URL=https://{auth}\nAPP_NAME='moukaeritai.work Auth'\n",
            "auth.caddy": f"{auth} {{\n}}\n",
            "initialize.py": f'HOST = "{auth}"',
            "pocket-id-login": f'ISSUER = "https://{auth}"',
            "pocket-id.service": f"Description=Pocket ID for {auth}\n",
            "pocket-id.socket": "SocketGroup=ubuntu\n",
            "branding/auth.svg": "<title>moukaeritai.work 認証</title>",
        }
        for name, text in files.items():
            (pocket / name).write_text(text)
        (pocket / "pocket-id-login").chmod(0o755)
        # Use small canonical fixtures so the tests also run in a renamed clone.
        sample = configure.MCP_SAMPLE
        files = {
            "oauth/verify.go": f'"https://{auth}"\n"{sample}"\n',
            "oauth/deploy/provision.py": f'HOST = "{auth}"\n',
            "oauth/deploy/searxng-oauth.socket": "SocketGroup=ubuntu\n",
            "oauth/deploy/Caddyfile.example": f"# site\n{sample} {{\n}}\n",
            "oauth/deploy/registration.json": json.dumps({"api": {"resource": f"https://{sample}/oauth/mcp"}}),
            "server.py": f'website_url="https://{sample}/"\nMETA="{sample}/error"\n',
            "web/index.html": f"https://{sample}/mcp",
            "web/server-icons.json": json.dumps([f"https://{sample}/a", f"https://{sample}/b"]),
        }
        for name, text in files.items():
            path = mcp / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        shutil.copytree(ROOT / "examples", mcp / "oauth/examples")
        args = pocket, mcp, "id.example.org", "search.example.org", "caddy", "Example 認証"
        page = mcp / "web/index.html"
        page.write_text("unrecognized")
        with self.assertRaises(ValueError):
            configure.plan(*args)
        self.assertIn(auth, (pocket / "pocket-id.env").read_text())
        page.write_text(files["web/index.html"])
        site = pocket / "auth.caddy"
        template = site.read_text()
        for unexpected in ("other." + template, template + "id.example.org {\n}\n"):
            site.write_text(unexpected)
            with self.assertRaises(ValueError):
                configure.plan(*args)
        site.write_text(template)
        changes = configure.plan(*args)
        self.assertEqual(len(changes), 15)
        configure.write_changes(changes)
        self.assertEqual(configure.plan(*args), {})
        self.assertEqual((pocket / "pocket-id.env").read_text(),
                         "APP_URL=https://id.example.org\nAPP_NAME='Example 認証'\n")
        self.assertEqual(stat.S_IMODE((pocket / "pocket-id-login").stat().st_mode), 0o755)
        self.assertIn(sample + "/error", (mcp / "server.py").read_text())
        self.assertIn("https://search.example.org/oauth/mcp",
                      (mcp / "oauth/deploy/registration.json").read_text())
        for original in (ROOT / "examples").glob("*.json"):
            self.assertEqual((mcp / "oauth/examples" / original.name).read_bytes(), original.read_bytes())
        with self.assertRaises(ValueError):
            configure.plan(pocket, mcp, "id.example.org", "other.example.org", "caddy", "Example 認証")
        site.write_text("other." + site.read_text())
        with self.assertRaises(ValueError):
            configure.plan(*args)
