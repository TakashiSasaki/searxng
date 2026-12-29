"""Customize the two public examples in fresh checkouts. Dry run by default."""
import argparse
import os
import re
import stat
import tempfile
from pathlib import Path

MCP = Path(__file__).resolve().parents[1]
AUTH_SAMPLE = "auth.moukaeritai.work"
MCP_SAMPLE = "searxng.moukaeritai.work"


def check_host(host):
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2 or not re.fullmatch("[a-z]+", labels[-1])
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in labels)):
        raise ValueError("Use a lowercase DNS hostname without scheme, port or path")


def plan(pocket, mcp, auth_host, mcp_host, proxy_group, app_name):
    """Check the entire input before writing. Never replace protocol keys or client URLs."""
    for host in (auth_host, mcp_host):
        check_host(host)
    if auth_host == mcp_host or {auth_host, mcp_host} & {AUTH_SAMPLE, MCP_SAMPLE}:
        raise ValueError("Choose two distinct hostnames under your control")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", proxy_group):
        raise ValueError("Expected a local proxy group name")
    if not re.fullmatch(r"[\w .-]{1,80}", app_name) or app_name.strip() != app_name:
        raise ValueError("Use 1-80 letters, digits, internal spaces, dots, underscores or dashes")

    changes = {}

    def edit(root, name, before, after, count=1, *, line_start=False):
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Expected a regular file in a fresh checkout at {path}")
        text = changes[path] if path in changes else path.read_text(encoding="utf-8")
        prefix = "^" if line_start else ""
        original = re.compile(prefix + re.escape(before), re.MULTILINE)
        desired = re.compile(prefix + re.escape(after), re.MULTILINE)
        old_count = len(original.findall(text))
        new_count = len(desired.findall(text))
        if before != after and old_count == count and not new_count:
            changes[path] = original.sub(lambda _: after, text)
        elif new_count != count or (before != after and old_count):
            raise ValueError(f"Unexpected template or different deployment in {path}")

    def hostname(root, name, pattern, before, after):
        edit(root, name, pattern.replace("HOSTNAME", before), pattern.replace("HOSTNAME", after),
             line_start=root == pocket)

    for name, pattern in (("pocket-id.env", "APP_URL=https://HOSTNAME\n"),
                          ("auth.caddy", "HOSTNAME {\n"),
                          ("initialize.py", 'HOST = "HOSTNAME"'),
                          ("pocket-id-login", 'ISSUER = "https://HOSTNAME"'),
                          ("pocket-id.service", 'Description=Pocket ID for HOSTNAME\n')):
        hostname(pocket, name, pattern, AUTH_SAMPLE, auth_host)
    edit(pocket, "pocket-id.env", "APP_NAME='moukaeritai.work Auth'", f"APP_NAME='{app_name}'",
         line_start=True)
    edit(pocket, "branding/auth.svg", ">moukaeritai.work 認証<", f">{app_name}<")
    for root, name in ((pocket, "pocket-id.socket"), (mcp, "oauth/deploy/searxng-oauth.socket")):
        edit(root, name, "SocketGroup=ubuntu\n", f"SocketGroup={proxy_group}\n", line_start=True)
    hostname(mcp, "oauth/verify.go", '"https://HOSTNAME"', AUTH_SAMPLE, auth_host)
    hostname(mcp, "oauth/deploy/provision.py", 'HOST = "HOSTNAME"', AUTH_SAMPLE, auth_host)
    for name, pattern in (("oauth/verify.go", '"HOSTNAME"'),
                          ("oauth/deploy/registration.json", '"https://HOSTNAME/oauth/mcp"'),
                          ("oauth/deploy/Caddyfile.example", "\nHOSTNAME {\n")):
        hostname(mcp, name, pattern, MCP_SAMPLE, mcp_host)
    for name, count in (("server.py", 1), ("web/server-icons.json", 2), ("web/index.html", 1)):
        edit(mcp, name, "https://" + MCP_SAMPLE + "/", "https://" + mcp_host + "/", count)
    return changes


def write_changes(changes):
    for path, text in changes.items():
        mode = stat.S_IMODE(path.stat().st_mode)
        with tempfile.TemporaryDirectory(dir=path.parent) as directory:
            candidate = Path(directory) / path.name
            with candidate.open("x", encoding="utf-8") as tmp:
                tmp.write(text)
            os.chmod(candidate, mode)
            os.replace(candidate, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pocket-id", type=Path, required=True, help="path to pocket-id-deploy")
    parser.add_argument("--auth-host", required=True)
    parser.add_argument("--mcp-host", required=True)
    parser.add_argument("--proxy-group", required=True, help="group used only by the trusted Caddy proxy")
    parser.add_argument("--app-name", help="defaults to the auth hostname")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="modify only the listed source files")
    action.add_argument("--check", action="store_true", help="fail if any source file still needs changing")
    args = parser.parse_args()
    try:
        changes = plan(args.pocket_id.resolve(), MCP, args.auth_host, args.mcp_host,
                       args.proxy_group, args.app_name or args.auth_host)
        for path in changes:
            print(path)
        if args.apply:
            write_changes(changes)
        elif changes:
            print("Review the files above, then repeat with --apply in your own copies.")
            if args.check:
                return 1
        print(f"Issuer https://{args.auth_host}")
        print(f"Resource https://{args.mcp_host}/oauth/mcp")
        return 0
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
