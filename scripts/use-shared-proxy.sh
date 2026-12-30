#!/bin/bash
# Puts TradeIntel behind a web server that already runs in Docker for other projects. Changes .env only (and keeps a
# copy). Usage: sudo bash scripts/use-shared-proxy.sh tradeintel.example.com [network]    docs/runbooks/shared-server.md
set -euo pipefail
cd "$(dirname "$0")/.."
name="${1:-}"; network="${2:-web}"
[[ "$name" =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ ]] || { echo "Give the address without https://, for example tradeintel.example.com" >&2; exit 2; }
[ -s .env ] || { echo "No .env here: run make env first" >&2; exit 1; }
range=$(docker network inspect "$network" --format '{{range .IPAM.Config}}{{println .Subnet}}{{end}}' | grep -m1 '\.') \
  || { echo "The Docker network $network was not found" >&2; exit 1; }

umask 077
cp .env ".env.before-$(date +%Y%m%d-%H%M%S)"
put() { # name value: replaces the line or adds it, and leaves owner and rights of the file alone
  local text
  text=$(grep -v "^$1=" .env || true)
  printf '%s\n%s=%s\n' "$text" "$1" "$2" >.env
}
put COMPOSE_FILE compose.yaml:compose.shared-proxy.yaml
put SHARED_NETWORK "$network"
put WEB_TRUSTED_PROXY "$range"
put TI_PUBLIC_WEB_URL "https://$name"
put TI_ALLOWED_ORIGINS "https://$name"
put TI_COOKIE_SECURE true
docker compose --profile not-used rm -sf web >/dev/null 2>&1 || true # The one with a port of its own
echo "Done for https://$name on the network $network ($range). Containers there now:"
docker network inspect "$network" --format '{{range .Containers}}{{println " " .Name}}{{end}}'
echo "Next: sudo make up"
