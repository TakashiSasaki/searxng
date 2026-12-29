"""One-shot provisioning on a private socket before Pocket ID starts.

Run only in the Pocket ID service's private network, with its database offline.
No static key, administrator session or end-user token is left behind.
"""
import http.client
import json
import os
import secrets
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

HOST = "auth.moukaeritai.work"
HERE = Path(__file__).resolve().parent
REG = json.loads((HERE / "registration.json").read_text())


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, sock):
        super().__init__(HOST, timeout=6)
        self.sockname = str(sock)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.sockname)


def request(sock, key, method, path, body=None, expected=(200, 201, 204)):
    headers = {"X-API-Key": key, "X-Real-IP": "127.0.0.1", "X-Forwarded-Proto": "https",
               "User-Agent": "Private MCP API registration"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body)
    conn = UnixHTTP(sock)
    try:
        conn.request(method, path, body, headers)
        res = conn.getresponse()
        raw = res.read()
        require(res.status in expected, f"{method} {path} returned HTTP {res.status}")
        return json.loads(raw) if raw else None
    finally:
        conn.close()


def wait_ready(proc, sock, timeout=45):
    """Pocket ID can bind the socket before migrations finish. Only retry GET."""
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        require(proc.poll() is None, "Private service startup failed")
        if sock.is_socket():
            info = sock.stat()
            require(info.st_mode & 0o077 == 0 and info.st_uid == os.getuid(),
                    "Unexpected socket permissions")
            conn = UnixHTTP(sock)
            conn.timeout = min(remaining, conn.timeout)
            try:
                conn.request("GET", "/healthz")
                status = conn.getresponse().status
                if status == 204:
                    return
                require(status == 503, f"GET /healthz returned HTTP {status}")
            except OSError:
                pass  # socket bound but not accepting connections yet
            finally:
                conn.close()
        time.sleep(min(0.2, remaining))
    raise RuntimeError("Private service readiness timed out")


def register(call):
    apis = "/api/admin/apis"
    spec = REG["api"]
    candidates = call("GET", apis)["data"]
    require(not any(a["resource"] == spec["resource"] for a in candidates),
            "Resource already exists. Refusing to overwrite an existing grant.")
    created = []
    try:
        api = call("POST", apis, spec)
        path = apis + "/" + quote(api["id"], safe="")
        created.append(path)
        if api["accessTokenSigningAlg"] != "RS256":
            call("PATCH", path, {"accessTokenSigningAlg": "RS256"})
        call("PUT", path + "/permissions", {"permissions": [REG["permission"]]})
        api = call("GET", path)
        require(api["resource"] == spec["resource"] and not api["allowCimdClients"] and
                api["accessTokenSigningAlg"] == "RS256", "Incorrect API")
        perm, = api["permissions"]
        require(perm["key"] == REG["permission"]["key"], "Incorrect permission")
        call("PUT", path + "/cimd-access", {"enabled": True, "permissionIds": [perm["id"]]})
        check = call("GET", path)
        require(check["allowCimdClients"] and len(check["permissions"]) == 1 and
                check["permissions"][0]["allowedForCimdClients"], "Unexpected CIMD grant")
        require(not call("GET", path + "/clients")["data"], "Unexpected explicit client grants")
        print("Validated SearXNG API and delegated CIMD access.", flush=True)
    except BaseException:
        for path in reversed(created):
            try:
                call("DELETE", path)
            except (OSError, RuntimeError, ValueError, http.client.HTTPException):
                print("Could not roll back new object", path, flush=True)
        raise


def provision(binary, env):
    require(env["APP_URL"] == "https://" + HOST, "Unexpected issuer")
    require((Path(env["DB_CONNECTION_STRING"]) / "pocket-id.db").is_file(), "Missing database")
    require(not any(env.get(k) for k in ("STATIC_API_KEY", "STATIC_API_KEY_FILE")), "Unexpected existing key")
    with tempfile.TemporaryDirectory(prefix="register-") as tmp:
        sock = Path(tmp) / "pid.sock"
        key = secrets.token_urlsafe(48)
        childenv = {k: v for k, v in env.items()
                    if k not in ("SYSTEMD_SOCKET", "NOTIFY_SOCKET") and not k.startswith("LISTEN_")}
        childenv.update(UNIX_SOCKET=str(sock), UNIX_SOCKET_MODE="0600", STATIC_API_KEY=key)
        proc = subprocess.Popen([binary], env=childenv, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_ready(proc, sock)
            register(lambda *args: request(sock, key, *args))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise


if __name__ == "__main__":
    from pwd import getpwnam
    require(os.getuid() == getpwnam("pocket-id").pw_uid and os.environ.get("SYSTEMD_SOCKET") == "true"
            and os.environ.get("DB_CONNECTION_STRING") == "/var/lib/pocket-id/data"
            and os.environ.get("INVOCATION_ID"), "Run only as an ExecStartPre of pocket-id.service")
    provision("/usr/local/lib/pocket-id/current/pocket-id", os.environ)
