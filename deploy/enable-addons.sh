#!/bin/bash
# Verify the runtime and save only successful integrations to the app environment.
set -euo pipefail
component=${1:?Choose search or vision}
envfile=/etc/aissistly/app.env
case "$component" in
  search)
    for locale in en-US zh-CN; do
        if [[ $locale == zh-CN ]]; then query='保温杯 供应商'; else query='insulated water bottle supplier'; fi
        curl -fsSG --max-time 20 http://127.0.0.1:8888/search \
            --data-urlencode "q=$query" --data-urlencode "language=$locale" --data-urlencode format=json |
            python3 -c 'import json,sys; d=json.load(sys.stdin); print("Matches:",len(d["results"])); assert d["results"]'
    done
    sed -i '/^AISSISTLY_SEARXNG_URL=/d' "$envfile"
    echo 'AISSISTLY_SEARXNG_URL=http://127.0.0.1:8888' >>"$envfile"
    ;;
  vision)
    # Warm the CPU runner before testing vision on shared VPS hardware.
    curl -fsS --retry 3 --retry-connrefused --max-time 300 http://127.0.0.1:11434/api/generate -H 'Content-Type: application/json' \
        -d '{"model":"qwen3.5:2b","prompt":"","stream":false,"think":false,"keep_alive":"10m","options":{"num_ctx":2048}}' >/dev/null
    cd /opt/aissistly/current/server
    runuser -u aissistly -- env PYTHONDONTWRITEBYTECODE=1 AISSISTLY_VISION=on AISSISTLY_VISION_MODEL=qwen3.5:2b /opt/aissistly/runtime/app/bin/python - <<'PY'
import base64
from pathlib import Path
from research import identify_image
sample = Path("../dist/models/AISSISTLY-container.webp").read_bytes()
matches, question = identify_image("data:image/webp;base64," + base64.b64encode(sample).decode())
print("Vision check:", matches, question)
assert matches, "No visual match returned for the authored container asset"
PY
    pid=$(systemctl show aissistly-vision.service -p MainPID --value)
    parallel=$(tr '\000' '\n' <"/proc/$pid/environ" | sed -n -E 's/^OLLAMA_NUM_PARALLEL=([12])$/\1/p')
    sed -i '/^AISSISTLY_VISION=/d; /^AISSISTLY_CHAT_MODEL=/d; /^AISSISTLY_VISION_MODEL=/d; /^AISSISTLY_MODEL_TIMEOUT=/d; /^AISSISTLY_CHAT_CONTEXT=/d; /^AISSISTLY_MODEL_CONCURRENCY=/d' "$envfile"
    echo 'AISSISTLY_VISION=on' >>"$envfile"
    echo 'AISSISTLY_CHAT_MODEL=qwen3.5:2b' >>"$envfile"
    echo 'AISSISTLY_VISION_MODEL=qwen3.5:2b' >>"$envfile"
    echo 'AISSISTLY_MODEL_TIMEOUT=240' >>"$envfile"
    echo 'AISSISTLY_CHAT_CONTEXT=2048' >>"$envfile"
    echo "AISSISTLY_MODEL_CONCURRENCY=${parallel:-1}" >>"$envfile"
    ;;
  *) echo 'Choose search or vision' >&2; exit 2 ;;
esac
systemctl restart aissistly
