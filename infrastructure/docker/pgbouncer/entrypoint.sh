#!/bin/sh
# Renders pgbouncer.ini and userlist.txt from the environment, then starts PgBouncer in the foreground.
set -eu
dir="${PGBOUNCER_RUNTIME_DIR:-/run/pgbouncer}"
umask 077
mkdir -p "$dir"
esc() { printf '%s' "$1" | sed 's/"/""/g'; }
cat >"$dir/userlist.txt" <<EOF
"ti_auth" "$(esc "$TI_DB_AUTH_PASSWORD")"
"ti_app" "$(esc "$TI_DB_APP_PASSWORD")"
"ti_platform" "$(esc "$TI_DB_PLATFORM_PASSWORD")"
"ti_worker" "$(esc "$TI_DB_WORKER_PASSWORD")"
EOF
upstream="host=${PGBOUNCER_UPSTREAM_HOST:-postgres} port=${PGBOUNCER_UPSTREAM_PORT:-5432}"
extra=""
if [ -n "${PGBOUNCER_EXTRA_DB:-}" ]; then extra="$PGBOUNCER_EXTRA_DB = $upstream"; fi
cat >"$dir/pgbouncer.ini" <<EOF
[databases]
${TI_DB_NAME:-tradeintel} = $upstream
$extra
[pgbouncer]
listen_addr = ${PGBOUNCER_LISTEN_ADDR:-0.0.0.0}
listen_port = ${PGBOUNCER_LISTEN_PORT:-6432}
unix_socket_dir =
pidfile = $dir/pgbouncer.pid
auth_type = scram-sha-256
auth_file = $dir/userlist.txt
pool_mode = transaction
max_client_conn = ${PGBOUNCER_MAX_CLIENT_CONN:-1000}
default_pool_size = ${PGBOUNCER_POOL_SIZE:-20}
server_idle_timeout = 300
ignore_startup_parameters = extra_float_digits
log_connections = 0
log_disconnections = 0
EOF
exec pgbouncer "$dir/pgbouncer.ini"
