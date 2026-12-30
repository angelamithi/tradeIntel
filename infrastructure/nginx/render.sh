#!/bin/sh
# Fills in ${VARIABLES} and leaves nginx's own $variables alone. Usage: render.sh <mode: http|tls> <output dir>
set -eu
src="$(cd "$(dirname "$0")" && pwd)"
mode="$1"; out="$2"
export NGINX_INCLUDE_DIR="$out/include"
export WEB_ROOT="${WEB_ROOT:-/srv/web}" WEB_PORT="${WEB_PORT:-8080}" WEB_TLS_PORT="${WEB_TLS_PORT:-8443}"
if [ "$mode" = tls ]; then : "${WEB_SERVER_NAME:?set the public host name}"; fi
export WEB_SERVER_NAME="${WEB_SERVER_NAME:-_}"
export API_UPSTREAM="${API_UPSTREAM:-api:8000}" TLS_DIR="${TLS_DIR:-/etc/nginx/certs}" ACME_DIR="${ACME_DIR:-/srv/acme}"
export WEB_RATE_PER_ADDRESS="${WEB_RATE_PER_ADDRESS:-100}" # More only for load tests from one machine
vars='${WEB_RATE_PER_ADDRESS} ${NGINX_INCLUDE_DIR} ${WEB_ROOT} ${WEB_PORT} ${WEB_TLS_PORT} ${API_UPSTREAM} ${TLS_DIR} ${ACME_DIR} ${WEB_SERVER_NAME}'
mkdir -p "$out/include"
envsubst "$vars" <"$src/$mode.conf" >"$out/default.conf"
for f in locations.conf security-headers.conf; do envsubst "$vars" <"$src/$f" >"$out/include/$f"; done
# Behind another web server everybody would share its address, and with it one limit. It has to send the real one.
: >"$out/include/proxy.conf"
if [ -n "${WEB_TRUSTED_PROXY:-}" ]; then
  printf 'set_real_ip_from %s;\nreal_ip_header X-Forwarded-For;\n' "$WEB_TRUSTED_PROXY" >"$out/include/proxy.conf"
fi
if [ "$mode" = tls ]; then
  echo 'add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;' >>"$out/include/security-headers.conf"
fi
