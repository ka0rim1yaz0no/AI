#!/bin/bash
# Run as root on the existing Linux VPS. Installs only AI/SSISTLY-owned runtime files.
set -euo pipefail
base=/opt/aissistly
if [[ -e $base && ! -e $base/.aissistly-install ]]; then
    echo "This directory belongs to an existing installation: $base" >&2
    exit 1
fi
install -d -m 755 "$base" "$base/releases" "$base/runtime"
touch "$base/.aissistly-install"
if ! command -v tesseract >/dev/null || ! tesseract --list-langs 2>/dev/null | grep -Fxq chi_sim; then
    DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l apt-get install -y --no-install-recommends --no-upgrade \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim tesseract-ocr-ind
fi
install -d -m 750 /etc/aissistly
if [[ ! -e /etc/aissistly/local-only ]]; then
    install -o root -g root -m 0444 /dev/null /etc/aissistly/local-only
fi
for name in aissistly aissistly-search aissistly-vision; do
    if ! getent passwd "$name" >/dev/null; then
        useradd --system --user-group --no-create-home --home-dir "/var/lib/$name" --shell /usr/sbin/nologin "$name"
    fi
    install -d -o "$name" -g "$name" -m 700 "/var/lib/$name"
done
uv="$base/runtime/uv"
if [[ ! -x $uv ]]; then
    archive=$(mktemp "$base/runtime/.uv.XXXXXX")
    curl -fLsS --retry 2 https://github.com/astral-sh/uv/releases/download/0.13.13/uv-x86_64-unknown-linux-gnu.tar.gz -o "$archive"
    echo "f5721ccf97321af0b405ca7d615a830a332848e3dfb293bcd93e95c829ab37a9  $archive" | sha256sum -c -
    tar -xzf "$archive" -C "$base/runtime" --strip-components=1 uv-x86_64-unknown-linux-gnu/uv
    rm -f "$archive"
fi
export UV_CACHE_DIR="$base/runtime/cache"
[[ -x $base/runtime/app/bin/python ]] || "$uv" venv --python /usr/bin/python3 "$base/runtime/app"
"$uv" pip install --python "$base/runtime/app/bin/python" 'gunicorn==26.2.0'
if [[ ! -e /etc/aissistly/app.env ]]; then
    install -m 600 /dev/null /etc/aissistly/app.env
    cat >/etc/aissistly/app.env <<'EOF'
AISSISTLY_PUBLIC=1
AISSISTLY_DB=/var/lib/aissistly/AISSISTLY.sqlite3
AISSISTLY_VISION=off
EOF
fi
install -m 644 "$(dirname "$0")/aissistly.service" /etc/systemd/system/aissistly.service
systemctl daemon-reload
