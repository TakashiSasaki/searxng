"""Run only via run-isolated.sh. All mutable identity data belongs to the test namespace."""

import base64
import hashlib
import http.client
import http.server
import importlib.util
import json
import os
import re
import runpy
import secrets
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import sync_playwright

gate = Path(__file__).resolve().parents[1]
mcp = gate.parent
host = "id.example.org"
search = "search.example.org"
client = "client.example.org"
resource = f"https://{search}/oauth/mcp"
clientid = f"https://{client}/oauth/client.json"
cb = f"https://{client}/cb"


def loadmodule(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def log(message):
    print(message, flush=True)


class CheckFailed(Exception):
    """Only use static diagnostics, never tokens, cookies, page text or request URLs."""


def require(ok, message):
    if not ok:
        raise CheckFailed(message)


@contextmanager
def service(command, environ):
    proc = subprocess.Popen(
        command,
        env=environ,
        cwd=lab,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def wait(proc, ready, name):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        require(proc.poll() is None, name + " exited")
        try:
            if ready():
                return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(0.1)
    raise CheckFailed(name + " did not become ready")


def connect(name, path, method="GET", body=None, headers=None, src="127.0.0.1"):
    conn = http.client.HTTPSConnection(name, 443, timeout=8, context=ctx, source_address=(src, 0))
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


def snapshot(name):
    # The public snapshots must remain unchanged in a customized site.
    raw = (gate / "examples" / (name + ".json")).read_text()
    return json.loads(
        raw.replace("https://auth.moukaeritai.work", "https://" + host).replace(
            "https://searxng.moukaeritai.work", "https://" + search
        )
    )


def private_file(name, data):
    fd = os.memfd_create(name)
    os.write(fd, data)
    os.fchmod(fd, 0o400)
    return f"/proc/{os.getpid()}/fd/{fd}"


def configure_tls():
    cert = lab / "cert.pem"
    key = os.memfd_create("temporary-tls")
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-days",
            "1",
            "-nodes",
            "-keyout",
            f"/proc/self/fd/{key}",
            "-out",
            cert,
            "-subj",
            "/CN=" + host,
            "-addext",
            f"subjectAltName=DNS:{host},DNS:{search},DNS:{client}",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        pass_fds=(key,),
    )
    os.fchmod(key, 0o400)
    tls = f"tls {cert} /proc/{os.getpid()}/fd/{key}"
    env["SSL_CERT_FILE"] = str(cert)
    return ssl.create_default_context(cafile=str(cert)), tls


def settings():
    values = dict(
        shlex.split(line)[0].split("=", 1)
        for line in (base / "pocket-id.env").read_text().splitlines()
        if line and not line.startswith("#")
    )
    values = {
        k: v.replace("/usr/local/lib/pocket-id/current", str(base))
        .replace("/var/lib/pocket-id", str(lab / "state"))
        .replace("/var/cache/pocket-id", str(lab / "cache"))
        for k, v in values.items()
    }
    require(values["APP_URL"] == "https://" + host, "configure the disposable issuer first")
    # Only the local test client can be discovered here. Never contact chatgpt.com.
    values.update(
        env,
        ENCRYPTION_KEY_FILE=private_file("encryption", secrets.token_hex(32).encode()),
        CIMD_URL_ALLOWLIST=json.dumps([clientid]),
        OUTBOUND_ALLOWED_HOSTS_CLIENT_METADATA="127.0.0.1",
    )
    return values


def boot():
    check = ["/usr/bin/python3", "-IB", base / "check-state.py"]
    result = subprocess.run(check, env=cfg, check=False, capture_output=True)
    require(result.returncode and b"Missing initialized" in result.stderr, "empty DB guard")
    credentials = lab / "first"
    (credentials / "owner").write_text("reviewer\n")
    (credentials / "bootstrap-email").write_text("reviewer@example.org\n")
    log("Initializing a disposable owner on a private socket.")
    setup.bootstrap(pocket, dict(cfg, CREDENTIALS_DIRECTORY=str(credentials)), locale="en")
    require(
        subprocess.run(check, env=cfg, check=False, capture_output=True).returncode == 0,
        "initialized DB guard",
    )
    log("Provisioning the SearXNG API once.")
    reg.provision(str(pocket), cfg)


def configure_caddy(tls):
    # Run the shipped imports and matchers. The lab adds TLS, local paths,
    # a synthetic client and a filtered, temporary access log for the MCP site.
    def site(template, name):
        return template.replace(name + " {", name + " {\n\t" + tls)

    auth = site((base / "auth.caddy").read_text(), host)
    auth = auth.replace("/run/pocket-id.sock", str(sock)).replace(
        "/usr/local/lib/pocket-id/current", str(lab)
    )
    (lab / "auth.caddy").write_text(auth)
    shutil.copytree(base / "branding", lab / "branding")
    shutil.copy2(mcp / "deploy/icons.caddy", lab)
    shutil.copytree(mcp / "web", lab / "web")
    route = (gate / "deploy/searxng.caddy").read_text()
    (lab / "searxng.caddy").write_text(route.replace("/run/searxng-oauth.sock", str(lab / "gw.sock")))
    body = site((gate / "deploy/Caddyfile.example").read_text(), search)
    body = body.replace("/usr/local/lib/mcp-oauth-gateway/current/web", str(lab / "web"))
    access = """
    log {
        output file discovery.log {
            mode 0600
            roll_disabled
        }
        format filter {
            wrap json
            fields {
                request delete
                resp_headers delete
                user_id delete
                msg delete
            }
        }
    }
"""
    body = body.replace(search + " {", search + " {" + access, 1)
    doc = {
        "client_id": clientid,
        "redirect_uris": [cb],
        "client_name": "Local test",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    (lab / "oauth").mkdir()
    (lab / "oauth/client.json").write_text(json.dumps(doc))
    body += f"""
{client} {{
    {tls}
    log_skip
    handle /oauth/client.json {{
        root * {lab}
        file_server
    }}
    handle /cb {{
        respond "OK" 200
    }}
}}
"""
    config = lab / "Caddyfile"
    config.write_text("{\n admin off\n auto_https off\n}\n" + body)
    check = subprocess.run([caddy, "validate", "--config", config], env=env, check=False, capture_output=True)
    require(check.returncode == 0, "temporary Caddy configuration")
    return [caddy, "run", "--config", config]


def one_time():
    login = runpy.run_path(str(base / "pocket-id-login"))
    result = subprocess.run(
        [pocket, "one-time-access-token", "reviewer"], env=cfg, check=False, capture_output=True, timeout=30
    )
    require(result.returncode == 0, "disposable code generation")
    return login["extract_code"](result.stdout)


def issue_grant(code):
    with sync_playwright() as play:
        browser = play.chromium.launch(
            executable_path=str(chrome),
            headless=True,
            args=[
                "--disable-background-networking",
                "--no-proxy-server",
                "--disable-dev-shm-usage",
                "--disable-gpu",
            ],
        )
        bc = browser.new_context(ignore_https_errors=True, locale="en-US")
        page = bc.new_page()
        page.set_default_timeout(15000)
        cdp = bc.new_cdp_session(page)
        cdp.send("WebAuthn.enable")
        auth = cdp.send(
            "WebAuthn.addVirtualAuthenticator",
            {
                "options": {
                    "protocol": "ctap2",
                    "transport": "internal",
                    "hasResidentKey": True,
                    "hasUserVerification": True,
                    "isUserVerified": True,
                    "automaticPresenceSimulation": True,
                }
            },
        )
        try:
            page.goto(f"https://{host}/login/alternative/code")
            page.get_by_label("Login code", exact=True).first.fill(code)
            page.get_by_role("button", name="Sign in", exact=True).click()
            page.get_by_role("button", name="Don’t stay signed in", exact=True).click()
            page.wait_for_url("**/signup/add-passkey*")
            log("First login accepted; registering a virtual passkey.")
            page.get_by_role("button", name="Add passkey", exact=True).click()
            page.wait_for_url("**/settings/account*")
            creds = cdp.send("WebAuthn.getCredentials", auth)["credentials"]
            require(len(creds) == 1 and creds[0]["rpId"] == host, "RP ID registered")
            del creds
            user = page.evaluate("async ()=>(await (await fetch('/api/users/me')).json()).id")
            require(str(uuid.UUID(user)) == user, "account ID")
            bc.grant_permissions(["clipboard-read", "clipboard-write"], origin="https://" + host)
            page.goto(f"https://{host}/settings/admin/users")
            page.get_by_role("row").filter(has_text="reviewer@example.org").first.click()
            page.wait_for_url("**/settings/admin/users/*")
            page.get_by_role("button", name="More actions", exact=True).last.click()
            page.get_by_role("menuitem", name="Copy user ID", exact=True).click()
            page.wait_for_function("async ident=>(await navigator.clipboard.readText())===ident", arg=user)
            page.evaluate("async ()=>await navigator.clipboard.writeText('')")
            log("Copy user ID in the admin user menu matched /api/users/me id.")
            log("Virtual passkey registered for id.example.org. Starting a fresh sign-in.")
            bc.clear_cookies()
            state = secrets.token_urlsafe(32)
            verifier = secrets.token_urlsafe(54)
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            )
            params = {
                "response_type": "code",
                "client_id": clientid,
                "redirect_uri": cb,
                "scope": "openid email offline_access searxng:read",
                "resource": resource,
                "state": state,
                "nonce": secrets.token_urlsafe(18),
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
            page.goto(f"https://{host}/authorize?" + urlencode(params))
            page.get_by_role("button", name="Sign in with passkey", exact=True).click()
            page.get_by_role("button", name="Don’t stay signed in", exact=True).or_(
                page.get_by_role("button", name=re.compile("^Continue to "))
            ).first.wait_for()
            if page.get_by_role("button", name="Don’t stay signed in", exact=True).is_visible():
                page.get_by_role("button", name="Don’t stay signed in", exact=True).click()
            page.get_by_role("button", name=re.compile("^Continue to ")).wait_for()
            require(
                "Search the web" in page.locator("body").inner_text(), "named scope not on consent screen"
            )
            log("CIMD test client and virtual sign-in succeeded. Consent screen shows the granted API scope.")
            page.get_by_role("button", name=re.compile("^Continue to ")).click()
            page.wait_for_url(cb + "?*")
            q = parse_qs(urlsplit(page.url).query)
            require(q.get("state") == [state] and "code" in q, "callback")
            token_req = urlencode(
                {
                    "grant_type": "authorization_code",
                    "client_id": clientid,
                    "redirect_uri": cb,
                    "code": q["code"][0],
                    "resource": resource,
                    "code_verifier": verifier,
                }
            )
            sc, _, data = connect(
                host,
                "/api/oidc/token",
                "POST",
                token_req,
                {"Content-Type": "application/x-www-form-urlencoded"},
            )
            require(sc == 200, "code exchange " + str(sc))
            res = json.loads(data)
            require("access_token" in res and "id_token" in res, "access and id tokens")
            sc, _, data = connect(
                host,
                "/api/oidc/userinfo",
                "GET",
                headers={"Authorization": "Bearer " + res["access_token"]},
            )
            require(sc == 200 and json.loads(data).get("sub") == user, "subject agrees with account")
            require("refresh_token" in res, "missing refresh token")
            log("PKCE exchange passed. UserInfo sub matched the copied user ID.")
            return user, res
        finally:
            browser.close()


class Upstream(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Cookie") or self.headers.get("Authorization"):
            self.send_error(400)
            return
        path = urlsplit(self.path).path
        if path == "/config":
            res = {
                "engines": [{"name": "fixture", "categories": ["general"], "enabled": True, "shortcut": "fx"}]
            }
        elif path == "/search":
            res = {
                "results": [
                    {
                        "title": "Synthetic alpha",
                        "url": "https://example.org/demo",
                        "content": "Synthetic result.",
                        "engine": "fixture",
                    }
                ],
                "unresponsive_engines": [],
            }
        else:
            self.send_error(404)
            return
        b = json.dumps(res).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


def rpc(path, method="tools/list", params=None, token=None, src="127.0.0.1"):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        h["Authorization"] = "Bearer " + token
    return connect(
        search,
        path,
        "POST",
        json.dumps({"jsonrpc": "2.0", "id": 13, "method": method, "params": params or {}}),
        h,
        src=src,
    )


def result(c, op):
    status, _h, b = c
    require(status == 200, op + " HTTP " + str(status))
    v = json.loads(b)
    require("result" in v and not v["result"].get("isError"), op + " MCP reply error")
    return v["result"]


@contextmanager
def start_gateway(subject):
    allowed.write_text(subject + "\n")
    allowed.chmod(0o600)
    path = lab / "gw.sock"
    path.unlink(missing_ok=True)
    with service(
        [
            "/usr/bin/systemd-socket-activate",
            "-l",
            path,
            "-E",
            "CREDENTIALS_DIRECTORY",
            "-E",
            "SSL_CERT_FILE",
            build / "gateway",
        ],
        dict(env, CREDENTIALS_DIRECTORY=str(allowed.parent)),
    ) as g:
        wait(
            g,
            lambda: path.is_socket() and connect(search, "/oauth/mcp")[0] == 401,
            "systemd-socket-activate",
        )
        yield g


def bridge_health():
    conn = http.client.HTTPConnection("127.0.0.1", 8781, timeout=2)
    try:
        conn.request("GET", "/healthz")
        return conn.getresponse().status == 200
    finally:
        conn.close()


def check_ip():
    require(connect(search, "/healthz")[0] == 200, "local health")
    require(connect(search, "/healthz", src="127.0.0.2")[0] == 403, "remote health")
    require(rpc("/mcp", src="127.0.0.2")[0] == 403, "IP denied")
    tools = result(rpc("/mcp"), "IP list")["tools"]
    # Demonstrate why the legacy route replaces Host before calling the SDK.
    conn = http.client.HTTPConnection("127.0.0.1", 8781, timeout=2)
    try:
        conn.request(
            "POST",
            "/mcp",
            b"{}",
            {
                "Content-Type": "application/json",
                "Host": search,
                "Accept": "application/json, text/event-stream",
            },
        )
        require(conn.getresponse().status == 421, "SDK public Host negative control")
    finally:
        conn.close()
    log("IP allow 200, deny 403. Direct public Host rejected (421), proxy rewrite accepted.")
    return tools


def check_metadata(auth, id_token):
    status, headers, _ = rpc("/oauth/mcp")
    path = "/.well-known/oauth-protected-resource/oauth/mcp"
    require(status == 401 and "https://" + search + path in headers["www-authenticate"], "401 challenge")
    status, _, data = connect(search, path)
    require(status == 200 and json.loads(data) == snapshot("oauth-protected-resource"), "resource metadata")
    require(rpc("/oauth/mcp", token=id_token)[0] == 401, "ID token")
    params = {
        "protocolVersion": "2025-11-25",
        "clientInfo": {"name": "Test", "version": "1"},
        "capabilities": {},
    }
    oauth = result(rpc("/oauth/mcp", "initialize", params, auth), "OAuth initialize")
    legacy = result(rpc("/mcp", "initialize", params), "IP initialize")
    info = oauth["serverInfo"]
    require(info == legacy["serverInfo"] and info["websiteUrl"] == "https://" + search + "/", "site identity")
    require(len(info["icons"]) == 2, "icon metadata")
    for icon in info["icons"]:
        parsed = urlsplit(icon["src"])
        require(
            parsed.hostname == search and parsed.scheme == "https" and connect(search, parsed.path)[0] == 200,
            "icon delivery",
        )
    log("Challenge 401, discovery 200, ID token 401. Website and icons match the lab domain.")


def compare_tools(ip_tools, auth):
    oauth_tools = result(rpc("/oauth/mcp", token=auth, src="127.0.0.2"), "OAuth list")["tools"]
    for tool in oauth_tools:
        meta = tool["_meta"]
        require(
            meta.pop("securitySchemes") == [{"type": "oauth2", "scopes": ["searxng:read"]}],
            "OAuth tool scope",
        )
        if not meta:
            del tool["_meta"]
    cases = [
        ("searxng_list_engines", {}, "fixture"),
        ("searxng_search", {"query": "synthetic", "engines": ["fixture"]}, "Synthetic alpha"),
    ]
    require(ip_tools == oauth_tools and len(ip_tools) == len(cases), "tool definitions differ")
    log("Tool definitions match including schemas and annotations, excluding OAuth metadata.")
    for name, arguments, expected in cases:
        results = []
        for path, token in (("/mcp", None), ("/oauth/mcp", auth)):
            value = result(rpc(path, "tools/call", {"name": name, "arguments": arguments}, token), name)
            require(expected in json.dumps(value), "synthetic response for " + name)
            structured = value["structuredContent"]
            if name == "searxng_search":
                structured["search_info"].pop("request_id", None)
            results.append(structured)
        require(results[0] == results[1], "different results for " + name)
        log(name + " returned matching data via IP and OAuth.")


def check_discovery():
    # Positive controls ensure a disabled or misdirected log cannot pass.
    path = lab / "discovery.log"
    offset = path.stat().st_size if path.exists() else 0
    require(connect(search, "/")[0] == 200, "first log control")
    for _ in range(12):
        probe = subprocess.run(
            [sys.executable, "-IB", gate / "check_discovery.py", "--mcp-host", search, "--auth-host", host],
            env=env, capture_output=True, timeout=40, check=False,
        )
        require(probe.returncode == 0, "discovery check")
    require(connect(search, "/test-log-control")[0] == 404, "second log control")
    with path.open("rb") as stream:
        stream.seek(offset)
        rows = [json.loads(line) for line in stream]
    require([row["status"] for row in rows] == [200, 404], "unexpected discovery log entries")
    require(all("request" not in row and "resp_headers" not in row for row in rows), "log filtering")
    log("12 discovery checks passed. Only the two controls appeared in the MCP site access log.")


def verify_gateway(user, tokens):
    auth = tokens["access_token"]
    id_token = tokens["id_token"]
    with start_gateway(str(uuid.uuid4())):
        require(rpc("/oauth/mcp", token=auth)[0] == 403, "unlisted subject")
        log("Unlisted user with a valid access token denied (403).")
    with start_gateway(user):
        check_discovery()
        tools = check_ip()
        check_metadata(auth, id_token)
        compare_tools(tools, auth)
        params = urlencode(
            {
                "grant_type": "refresh_token",
                "client_id": clientid,
                "refresh_token": tokens["refresh_token"],
                "resource": resource,
            }
        )
        status, _, data = connect(
            host, "/api/oidc/token", "POST", params, {"Content-Type": "application/x-www-form-urlencoded"}
        )
        require(status == 200, "token refresh")
        refreshed = result(rpc("/oauth/mcp", token=json.loads(data)["access_token"]), "renewed access")
        require(len(refreshed["tools"]) == len(tools), "renewed tool access")
        log("Token refresh and subsequent tools/list succeeded.")
    fixture = {
        "Subject": user,
        "Token": auth,
        "IDToken": id_token,
        "JWKS": json.loads(connect(host, "/.well-known/jwks.json")[2]),
    }
    test = subprocess.run(
        [build / "gateway.test", "-test.run", "^TestIsolatedGrant$", "-test.v"],
        check=False,
        input=json.dumps(fixture).encode(),
        env=env,
        capture_output=True,
        timeout=30,
    )
    require(test.returncode == 0 and b"--- PASS: TestIsolatedGrant" in test.stdout, "integration_test.go")
    log("TestIsolatedGrant passed with temporary credentials supplied by an anonymous pipe.")


def exercise():
    user, tokens = issue_grant(one_time())
    args = [mcp / "run.sh", "--transport", "streamable-http", "--host", "127.0.0.1", "--port", "8781"]
    command_env = dict(env, SEARXNG_URL="http://127.0.0.1:8081", PYTHONDONTWRITEBYTECODE="1")
    with http.server.ThreadingHTTPServer(("127.0.0.1", 8081), Upstream) as upstream:
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        try:
            with service(args, command_env) as backend:
                wait(backend, bridge_health, "MCP backend")
                verify_gateway(user, tokens)
        finally:
            upstream.shutdown()


def run():
    boot()
    proxy = configure_caddy(tls)
    with service([pocket], dict(cfg, UNIX_SOCKET=str(sock), UNIX_SOCKET_MODE="0600")) as server:
        wait(
            server,
            lambda: sock.is_socket() and setup.request(sock, "GET", "/healthz")[0] == 204,
            "Pocket ID",
        )
        with service(proxy, env) as process:
            wait(process, lambda: connect(host, "/.well-known/openid-configuration")[0] == 200, "Caddy")
            for path in ("/api/signup/setup", "/api/admin/mcp", "/healthz"):
                require(connect(host, path)[0] == 404, "public deny")
            for name in ("openid-configuration", "oauth-authorization-server"):
                actual = json.loads(connect(host, "/.well-known/" + name)[2])
                require(actual == snapshot(name), name)
            log("TLS, private path protection and issuer discovery passed.")
            exercise()


if __name__ == "__main__":
    if (
        os.getuid() == 0
        or os.getpid() != 1
        or len(sys.argv) != 6
        or [name for _, name in socket.if_nameindex()] != ["lo"]
        or Path("/etc/hosts").read_text().strip() != f"127.0.0.1 localhost {host} {search} {client}"
    ):
        sys.exit("Use tests/run-isolated.sh in a disposable environment.")
    os.umask(0o077)
    base, pocket, caddy, chrome, build = map(Path, sys.argv[1:])
    setup = loadmodule(base / "initialize.py", "setup")
    reg = loadmodule(gate / "deploy/provision.py", "reg")
    with tempfile.TemporaryDirectory(prefix="mcp-", dir="/dev/shm") as directory:
        lab = Path(directory)
        os.chdir(lab)
        env = dict(
            os.environ,
            HOME=directory,
            TMPDIR=directory,
            XDG_CACHE_HOME=str(lab / "cache"),
            XDG_CONFIG_HOME=str(lab / "conf"),
            XDG_DATA_HOME=str(lab / "xdg"),
        )
        os.environ.update(env)
        tempfile.tempdir = directory
        for folder in ("state", "cache", "first", "credentials"):
            (lab / folder).mkdir(mode=0o700)
        sock = lab / "pid.sock"
        allowed = lab / "credentials/subjects"
        try:
            ctx, tls = configure_tls()
            cfg = settings()
            run()
        except BaseException as error:  # noqa: BLE001
            # Keep diagnostics useful without echoing request bodies, URLs or browser exceptions.
            import traceback

            frames = [
                str(f.lineno) for f in traceback.extract_tb(error.__traceback__) if f.filename == __file__
            ]
            reason = str(error) if isinstance(error, CheckFailed) else type(error).__name__
            sys.exit(f"Lab failed at isolated.py lines {', '.join(frames)} ({reason})")
    log("Isolated verification passed.")
