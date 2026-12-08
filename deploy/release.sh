#!/bin/bash
set -euo pipefail
archive=$(realpath "$1")
base=/opt/aissistly
test -f "$base/.aissistly-install"
test -d /etc/aissistly
if [[ ! -e /etc/aissistly/local-only ]]; then
    install -o root -g root -m 0444 /dev/null /etc/aissistly/local-only
fi
test -f /etc/aissistly/local-only
test ! -L /etc/aissistly/local-only
test "$(stat -c '%u:%g:%a' /etc/aissistly/local-only)" = "0:0:444"
version=$(date -u +%Y%m%dT%H%M%SZ)-$(sha256sum "$archive" | cut -c1-8)
release="$base/releases/$version"
mkdir -m 755 "$release"
tar --no-same-owner -xzf "$archive" -C "$release"
chmod -R a+rX "$release"
test -s "$release/dist/index.html"
test -s "$release/server/app.py"
test -s "$release/server/research.py"
test -s "$release/server/sources.py"
"$base/runtime/uv" pip install --python "$base/runtime/app/bin/python" --only-binary=:all: -r "$release/server/requirements-host.txt"
previous=$(readlink -e "$base/current" || true)
ln -s "$release" "$base/current.$version"
mv -Tf "$base/current.$version" "$base/current"
systemctl enable aissistly >/dev/null
systemctl restart aissistly
for _ in {1..15}; do
    if curl -fsS --max-time 2 http://127.0.0.1:8786/api/status; then
        echo; echo "Active release $version"; exit 0
    fi
    sleep 1
done
if [[ -d "$previous/server" && "$previous" != "$release" ]]; then
    ln -s "$previous" "$base/restore.$version"
    mv -Tf "$base/restore.$version" "$base/current"
    systemctl restart aissistly
    echo "Restored $previous after failed health check" >&2
fi
exit 1
