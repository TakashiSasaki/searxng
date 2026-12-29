"""Offline checks using copies of the public metadata. Never contact a service."""
import http.client
import importlib.util
import io
import json
import ssl
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("discovery", ROOT / "check_discovery.py")
discovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(discovery)
MCP, AUTH = "search.example.org", "id.example.org"
ARGS = ["--mcp-host", MCP, "--auth-host", AUTH]
PATH = "/.well-known/oauth-protected-resource/oauth/mcp"
CHALLENGE = f'Bearer resource_metadata="https://{MCP}{PATH}", scope="searxng:read"'


def fixture(name):
    raw = (ROOT / "examples" / f"{name}.json").read_text()
    return json.loads(raw.replace("searxng.moukaeritai.work", MCP).replace("auth.moukaeritai.work", AUTH))


def response(status=200, doc=None, challenge=None):
    r = Mock(status=status, headers=http.client.HTTPMessage())
    if challenge:
        r.headers["WWW-Authenticate"] = challenge
    r.headers["Content-Type"] = "application/json; charset=UTF-8"
    r.read.return_value = json.dumps(doc).encode()
    return r


def sequence():
    return [
        response(401, challenge=CHALLENGE),
        response(doc=fixture("oauth-protected-resource")),
        response(doc=fixture("oauth-authorization-server")),
        response(doc=fixture("openid-configuration")),
    ]


class DiscoveryTests(unittest.TestCase):
    def invoke(self, responses, result, args=ARGS):
        out, err = io.StringIO(), io.StringIO()
        connections = [Mock() for _ in responses]
        for c, r in zip(connections, responses):
            c.getresponse.return_value = r
        with patch.object(http.client, "HTTPSConnection", side_effect=connections) as create:
            with redirect_stderr(err), redirect_stdout(out):
                self.assertEqual(discovery.main(args), result)
        self.assertEqual(create.call_count, len(responses))
        for c in connections:
            c.request.assert_called_once()
            c.close.assert_called_once_with()
        self.assertNotIn("private-fixture", out.getvalue() + err.getvalue())
        return create.call_args_list, connections, err.getvalue()

    def test_exact_requests_without_credentials(self):
        calls, clients, error = self.invoke(sequence(), 0)
        self.assertEqual(error, "")
        self.assertEqual(calls, [call(h, timeout=8) for h in (MCP, MCP, AUTH, AUTH)])
        expected = [("POST", "/oauth/mcp"), ("GET", PATH),
                    ("GET", "/.well-known/oauth-authorization-server"),
                    ("GET", "/.well-known/openid-configuration")]
        for c, target in zip(clients, expected):
            req = c.request.call_args
            self.assertEqual(req.args, target)
            self.assertLessEqual(set(req.kwargs["headers"]), {"Accept", "Content-Type"})
            if target[0] == "POST":
                self.assertEqual(json.loads(req.kwargs["body"])["method"], "initialize")
            else:
                self.assertIsNone(req.kwargs["body"])

    def test_explicit_scope(self):
        rows = sequence()
        rows[0] = response(401, challenge=CHALLENGE.replace("searxng:read", "example:full"))
        rows[1] = response(doc=dict(fixture("oauth-protected-resource"), scopes_supported=["example:full"]))
        self.invoke(rows, 0, ARGS + ["--scope", "example:full"])

    def test_no_redirects_or_retries(self):
        for status in (200, 302, 403, 404, 429, 503):
            with self.subTest(status=status):
                r = response(status, "private-fixture")
                r.headers["Location"] = "https://private-fixture.example.org/"
                self.assertIn(f"HTTP {status}", self.invoke([r], 1)[2])
                r.read.assert_not_called()
        self.invoke(sequence()[:2] + [response(404)], 1)

    def test_challenge_is_checked_before_using_metadata(self):
        for value in (None, "Basic", "Bearer private-fixture", CHALLENGE + ', error="invalid_token"',
                      CHALLENGE.replace(MCP, "private-fixture.example.org"),
                      CHALLENGE + ', SCOPE="other"', CHALLENGE.replace("read", "full")):
            with self.subTest(value=value):
                self.invoke([response(401, challenge=value)], 1)
        r = sequence()[0]
        r.headers["WWW-Authenticate"] = CHALLENGE
        self.invoke([r], 1)

    def test_resource_must_match_expected_profile(self):
        for field in ("resource", "authorization_servers", "scopes_supported", "bearer_methods_supported"):
            with self.subTest(field=field):
                doc = fixture("oauth-protected-resource")
                doc[field] = ["https://private-fixture.example.org"]
                self.assertIn(field, self.invoke([sequence()[0], response(doc=doc)], 1)[2])

    def test_both_issuer_documents_are_checked(self):
        for index in (2, 3):
            for field in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri",
                          "client_id_metadata_document_supported", "code_challenge_methods_supported",
                          "response_types_supported", "token_endpoint_auth_methods_supported"):
                with self.subTest(index=index, field=field):
                    doc = fixture("openid-configuration")
                    doc[field] = "private-fixture"
                    self.invoke(sequence()[:index] + [response(doc=doc)], 1)

    def test_reject_bad_json_and_large_documents(self):
        for data in (b"private-fixture", b"[]", b" " * (discovery.MAX_SIZE + 1)):
            r = response()
            r.read.return_value = data
            self.invoke([sequence()[0], r], 1)
            r.read.assert_called_once_with(discovery.MAX_SIZE + 1)
        r = sequence()[1]
        r.headers.replace_header("Content-Type", "text/html")
        self.invoke([sequence()[0], r], 1)
        r.read.assert_not_called()

    def test_transport_error_is_redacted(self):
        for exc in (TimeoutError, ssl.SSLError, OSError, http.client.HTTPException):
            r = sequence()[1]
            r.read.side_effect = exc("private-fixture")
            self.invoke([sequence()[0], r], 1)

    def test_invalid_input_never_connects(self):
        with patch.object(http.client, "HTTPSConnection") as create, redirect_stderr(io.StringIO()):
            for args in (["--mcp-host", AUTH], ["--auth-host", "id.example.org:443"],
                         ["--mcp-host", "https://example.org/mcp"], ["--scope", "read write"],
                         ["--mcp-host", "localhost"], ["--auth-host", "id." + "t" * 64]):
                with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                    discovery.main(ARGS + args)
                self.assertEqual(error.exception.code, 2)
            create.assert_not_called()
