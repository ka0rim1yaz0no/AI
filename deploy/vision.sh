#!/bin/bash
# Dedicated CPU-only Ollama service with the explicitly installed local image model.
set -euo pipefail
base=/opt/aissistly/runtime
dst="$base/ollama"
install -d -m 755 "$dst"
if [[ ! -x $dst/bin/ollama ]]; then
    archive=$(mktemp "$base/.ollama.XXXXXX")
    curl -fLsS --retry 2 https://github.com/ollama/ollama/releases/download/v0.40.21/ollama-linux-amd64.tar.zst -o "$archive"
    echo "cd138f8e33433ad7d5c227859e7dc04f6333e69fb1ad1729da5d972602064d7b  $archive" | sha256sum -c -
    tar --zstd -xf "$archive" -C "$dst" --exclude='*/cuda*' --exclude='*/vulkan*' --exclude='*/rocm*'
    rm -f "$archive"
fi
install -m 644 "$(dirname "$0")/aissistly-vision.service" /etc/systemd/system/aissistly-vision.service
systemctl daemon-reload
systemctl enable aissistly-vision.service
systemctl restart aissistly-vision.service
for _ in {1..20}; do
    if curl -fsS --max-time 2 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then break; fi
    sleep 1
done
curl -fsS --max-time 900 http://127.0.0.1:11434/api/pull -H 'Content-Type: application/json' -d '{"model":"qwen3.5:2b","stream":false}' | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d); assert d.get("status")=="success"'
