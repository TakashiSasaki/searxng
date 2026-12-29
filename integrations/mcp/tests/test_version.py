"""The adapter is a subdirectory of the public fork, or a standalone release."""
import unittest
from pathlib import Path
from unittest.mock import patch

import version


class VersionTests(unittest.TestCase):
    def test_git_checkout_layouts(self):
        with patch.object(version, "ROOT", Path("/example/integrations/mcp")):
            for top in ("/example", "/example/integrations/mcp"):
                for status, suffix in (("", ""), (" M server.py", ".dirty")):
                    with (self.subTest(top=top, status=status),
                          patch.object(version.subprocess, "check_output",
                                       side_effect=[top, "0123456789ab", status])):
                        self.assertEqual(version.version(), version.BASE + "+local.0123456789ab" + suffix)

    def test_unrelated_parent_repository(self):
        with (patch.object(version, "ROOT", Path("/example/download/mcp")),
              patch.object(version.subprocess, "check_output", return_value="/example")):
            self.assertEqual(version.version(), version.BASE + "+local.archive")
