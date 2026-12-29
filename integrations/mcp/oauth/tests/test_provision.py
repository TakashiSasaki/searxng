"""Exercise readiness and one-shot registration without an account or network."""
import importlib.util
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("provision", ROOT / "deploy/provision.py")
provision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provision)


class ProvisionTests(unittest.TestCase):
    def setUp(self):
        self.proc = Mock()
        self.proc.poll.return_value = None
        self.sock = Mock()
        self.sock.stat.return_value = SimpleNamespace(st_mode=0o600, st_uid=os.getuid())
        client = self.enterContext(patch.object(provision, "UnixHTTP"))
        self.conn = client.return_value
        self.conn.timeout = 6
        self.enterContext(patch.object(provision.time, "sleep"))

    def test_retry_readiness_only(self):
        self.conn.getresponse.side_effect = [
            ConnectionRefusedError(), SimpleNamespace(status=503), SimpleNamespace(status=204)
        ]
        provision.wait_ready(self.proc, self.sock)
        self.assertEqual(self.conn.request.call_args_list, [call("GET", "/healthz")] * 3)
        self.assertEqual(self.conn.close.call_count, 3)

    def test_readiness_deadline(self):
        self.conn.getresponse.return_value.status = 503
        with (patch.object(provision.time, "monotonic", side_effect=[0, 0, 46]),
              self.assertRaisesRegex(RuntimeError, "timed out")):
            provision.wait_ready(self.proc, self.sock)
        self.conn.request.assert_called_once()

    def test_wrong_status_or_child_exit(self):
        self.conn.getresponse.return_value.status = 404
        with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
            provision.wait_ready(self.proc, self.sock)
        self.proc.poll.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "startup failed"):
            provision.wait_ready(self.proc, self.sock)
        self.conn.request.assert_called_once()

    def test_socket_permissions_checked_before_request(self):
        self.sock.stat.return_value.st_mode = 0o660
        with self.assertRaisesRegex(RuntimeError, "socket permissions"):
            provision.wait_ready(self.proc, self.sock)
        self.conn.request.assert_not_called()

    def test_no_mutation_on_duplicate(self):
        api = Mock(return_value={"data": [provision.REG["api"]]})
        with self.assertRaisesRegex(RuntimeError, "already exists"):
            provision.register(api)
        api.assert_called_once_with("GET", "/api/admin/apis")

    def test_failed_write_is_never_replayed(self):
        api = Mock(side_effect=[{"data": []}, ConnectionResetError()])
        with self.assertRaises(ConnectionResetError):
            provision.register(api)
        self.assertEqual(api.call_args_list, [
            call("GET", "/api/admin/apis"), call("POST", "/api/admin/apis", provision.REG["api"])
        ])

    def test_rollback_only_our_new_object(self):
        api = Mock(side_effect=[
            {"data": []}, {"id": "new", "accessTokenSigningAlg": "RS256"},
            RuntimeError("PUT failed"), None,
        ])
        with self.assertRaisesRegex(RuntimeError, "PUT failed"):
            provision.register(api)
        self.assertEqual(api.call_args_list[-1], call("DELETE", "/api/admin/apis/new"))
        self.assertEqual(api.call_count, 4)
