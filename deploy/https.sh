#!/bin/bash
set -euo pipefail
host=aissistly.srv1624366.hstgr.cloud
target=/etc/nginx/sites-available/aissistly
enabled=/etc/nginx/sites-enabled/aissistly
cert="/etc/letsencrypt/live/$host/fullchain.pem"
test -e /opt/aissistly/.aissistly-install
install -d -m 755 /var/lib/aissistly-acme/.well-known/acme-challenge
if [[ ! -f $cert ]]; then
    if [[ -e $target ]] && ! grep -Fq "server_name $host;" "$target"; then
        echo "The nginx configuration path is occupied." >&2; exit 1
    fi
    cat >"$target" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $host;
    location ^~ /.well-known/acme-challenge/ { root /var/lib/aissistly-acme; }
    location / { return 503; }
}
EOF
    [[ -e $enabled ]] || ln -s "$target" "$enabled"
    nginx -t
    systemctl reload nginx
    certbot certonly --non-interactive --webroot -w /var/lib/aissistly-acme \
      --cert-name "$host" -d "$host" --keep-until-expiring \
      --deploy-hook 'nginx -t && systemctl reload nginx'
fi
install -m 644 "$(dirname "$0")/nginx.conf" "$target"
[[ -e $enabled ]] || ln -s "$target" "$enabled"
nginx -t
systemctl reload nginx
for _ in {1..8}; do
    if curl -fsS --max-time 5 "https://$host/api/status"; then exit 0; fi
    sleep 1
done
exit 1
