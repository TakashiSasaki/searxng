"""Check this MCP gateway and Pocket ID before connecting a client. No credentials needed."""

import argparse
import http.client
import json
import re
import ssl
import sys
from urllib.request import parse_http_list

ENDPOINT = "/oauth/mcp"
RESOURCE_DOC = "/.well-known/oauth-protected-resource" + ENDPOINT
ISSUER_DOCS = ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration")
MAX_SIZE = 128 * 1024


class CheckFailed(Exception):
    """Report only the failing stage or field, never response contents."""


def require(condition, description):
    if not condition:
        raise CheckFailed(description)


def hostname(value):
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if len(value) > 253 or not re.fullmatch(rf"(?:{label}\.)+[a-z]{{1,63}}", value):
        raise argparse.ArgumentTypeError("Use a lowercase DNS name without scheme, port or path")
    return value


def request(host, path, body=None):
    method = "GET" if body is None else "POST"
    expected = 200 if method == "GET" else 401
    headers = {"Accept": "application/json"}
    if body is not None:
        headers.update({"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    # No ambient cookies, bearer tokens, redirects, proxy discovery or retries.
    connection = http.client.HTTPSConnection(host, timeout=8)
    try:
        print(f"{method} https://{host}{path}", flush=True)
        connection.request(method, path, body=body, headers=headers)
        r = connection.getresponse()
        require(r.status == expected, f"HTTP {r.status} (expected {expected})")
        if body is not None:
            challenges = r.headers.get_all("WWW-Authenticate", [])
            require(len(challenges) == 1, "expected a single Bearer challenge")
            return challenges[0]
        require(r.headers.get_content_type() == "application/json", "expected a JSON document")
        raw = r.read(MAX_SIZE + 1)
        require(len(raw) <= MAX_SIZE, "document too large")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            raise CheckFailed("invalid JSON") from None
        require(isinstance(data, dict), "expected a JSON object")
        return data
    except ssl.SSLError:
        raise CheckFailed("TLS connection or certificate verification failed") from None
    except TimeoutError:
        raise CheckFailed("connection or response timed out") from None
    except (OSError, http.client.HTTPException):
        raise CheckFailed("DNS, network or HTTP transport failure") from None
    finally:
        connection.close()


def check_challenge(value, metadata_url, scope):
    scheme, _, fields = value.partition(" ")
    require(scheme.lower() == "bearer", "expected Bearer")
    params = {}
    for field in parse_http_list(fields):
        match = re.fullmatch(r'([\w-]+)\s*=\s*"([^"]*)"', field)
        require(match is not None, "unexpected challenge format")
        key, val = match.groups()
        require(key.lower() not in params, "duplicate challenge parameter")
        params[key.lower()] = val
    require("error" not in params, "unexpected OAuth error for a request without a token")
    require(params.get("resource_metadata") == metadata_url, "resource_metadata URL mismatch")
    require(params.get("scope") == scope, "challenge scope mismatch")


def check_issuer(doc, issuer):
    for key, path in (
        ("issuer", ""),
        ("authorization_endpoint", "/authorize"),
        ("token_endpoint", "/api/oidc/token"),
        ("jwks_uri", "/.well-known/jwks.json"),
    ):
        require(doc.get(key) == issuer + path, key + " mismatch")
    require(doc.get("client_id_metadata_document_supported") is True, "CIMD not advertised")
    for key, item in (
        ("code_challenge_methods_supported", "S256"),
        ("response_types_supported", "code"),
        ("token_endpoint_auth_methods_supported", "none"),
    ):
        options = doc.get(key)
        require(isinstance(options, list) and item in options, f"{key} missing {item}")


def check(mcp_host, auth_host, scope):
    origin = "https://" + mcp_host
    issuer = "https://" + auth_host
    body = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                   "clientInfo": {"name": "discovery-check", "version": "1"}},
    }).encode()
    check_challenge(request(mcp_host, ENDPOINT, body), origin + RESOURCE_DOC, scope)
    print("  401 OK (Bearer challenge)")
    # Derive every destination from operator input, never from an untrusted response.
    resource = request(mcp_host, RESOURCE_DOC)
    require(resource.get("resource") == origin + ENDPOINT, "resource mismatch")
    require(resource.get("authorization_servers") == [issuer], "authorization_servers mismatch")
    require(resource.get("scopes_supported") == [scope], "scopes_supported mismatch")
    require(resource.get("bearer_methods_supported") == ["header"], "bearer_methods_supported mismatch")
    print("  200 OK (resource, issuer and scope)")
    for path in ISSUER_DOCS:
        check_issuer(request(auth_host, path), issuer)
        print("  200 OK (Pocket ID, CIMD and PKCE S256)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mcp-host", type=hostname, required=True)
    parser.add_argument("--auth-host", type=hostname, required=True)
    parser.add_argument("--scope", default="searxng:read", help="one expected API scope")
    args = parser.parse_args(argv)
    if args.mcp_host == args.auth_host or not re.fullmatch(r"[a-zA-Z0-9_.:-]+", args.scope):
        parser.error("Specify two distinct hosts and one scope")
    try:
        check(args.mcp_host, args.auth_host, args.scope)
    except CheckFailed as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    print("Discovery passed. Sign-in and tool authorization have not been tested.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
