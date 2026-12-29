#!/bin/bash
# Run in two disposable checkouts configured as described in tests/README.md.
# No live credentials, tunnels, system units or public endpoints are used.
set -euo pipefail
umask 077
if [[ $# != 4 || $EUID == 0 ]]; then
    echo "Run as a regular user: bash tests/run-isolated.sh POCKET_REPO POCKET_BINARY CADDY CHROMIUM" >&2
    exit 2
fi
pocket=$(realpath -e -- "$1")
binary=$(realpath -e -- "$2")
caddy=$(realpath -e -- "$3")
chrome=$(realpath -e -- "$4")
cd "$(dirname -- "$0")/.."
[[ -x $binary && -x $caddy && -x $chrome && -x ../.venv/bin/python ]]
python="$PWD/.venv/bin/python"
"$python" -IB -c 'import playwright.sync_api'
"$python" -IB configure.py --pocket-id "$pocket" --auth-host id.example.org \
    --mcp-host search.example.org --proxy-group caddy --app-name 'Example Auth' --check
work=$(mktemp -d /tmp/mcp-e2e.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
CGO_ENABLED=0 go build -trimpath -o "$work/gateway" .
CGO_ENABLED=0 go test -tags=integration -c -o "$work/gateway.test" .

# Only create namespaces, set up loopback and a private tmpfs as root.
# Never write to the host's /etc/hosts, network settings or service manager.
sudo /usr/bin/unshare --net --mount --propagation private --pid --fork --mount-proc \
    --kill-child -- /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin /bin/bash -euc '
    test "$(readlink /proc/self/ns/net)" != "$3"
    test "$(readlink /proc/self/ns/mnt)" != "$4"
    test "$$" = 1
    ip link set lo up
    echo 0 > /proc/sys/net/ipv4/ip_unprivileged_port_start
    mount -t tmpfs -o mode=1777,size=512M,nosuid,nodev tmpfs /dev/shm
    printf "%s\n" "127.0.0.1 localhost id.example.org search.example.org client.example.org" >/dev/shm/hosts
    chmod 0444 /dev/shm/hosts
    mount --bind /dev/shm/hosts /etc/hosts
    exec setpriv --reuid="$1" --regid="$2" --clear-groups --no-new-privs \
        env -i HOME=/dev/shm LANG=C.UTF-8 PATH=/usr/bin:/bin GOMAXPROCS=3 "${@:5}"
' _ "$(id -u)" "$(id -g)" "$(readlink /proc/self/ns/net)" "$(readlink /proc/self/ns/mnt)" \
    "$python" -IB "$PWD/tests/isolated.py" "$pocket" "$binary" "$caddy" "$chrome" "$work"
