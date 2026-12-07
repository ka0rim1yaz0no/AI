#!/bin/bash
# Private JSON search for the trade analyst. Bootstrap must run first.
set -euo pipefail
base=/opt/aissistly/runtime
export UV_CACHE_DIR="$base/cache"
export UV_PYTHON_INSTALL_DIR="$base/python"
export UV_PYTHON_BIN_DIR="$base/python-bin"
src="$base/searxng"
ref=41017942909eb759cf3f0ed820d7b8001582ef0a
if [[ ! -e "$src/.git" ]]; then
    git init -q "$src"
    git -C "$src" remote add origin https://github.com/searxng/searxng.git
fi
if [[ $(git -C "$src" rev-parse --verify -q HEAD || true) != "$ref" ]]; then
    git -C "$src" fetch --depth=1 origin "$ref"
    git -C "$src" checkout -q --detach "$ref"
fi
[[ -x $base/search313/bin/python ]] || "$base/uv" venv --python 3.13 "$base/search313"
"$base/uv" pip install --python "$base/search313/bin/python" -r "$src/requirements.txt" 'gunicorn==26.2.0'
site=/var/lib/aissistly-search/settings.yml
if [[ ! -e $site ]]; then
    secret=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
    install -o aissistly-search -g aissistly-search -m 600 /dev/null "$site"
    cat >"$site" <<EOF
use_default_settings: true
server:
  secret_key: '$secret'
  limiter: false
  image_proxy: false
search:
  formats: [html, json]
outgoing:
  request_timeout: 3
  max_request_timeout: 6
EOF
fi
install -m 644 "$(dirname "$0")/aissistly-search.service" /etc/systemd/system/aissistly-search.service
systemctl daemon-reload
systemctl enable aissistly-search.service
systemctl restart aissistly-search.service
