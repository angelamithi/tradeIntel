#!/usr/bin/env bash
# Runs PostgreSQL, PgBouncer and two Redis instances without Docker, on the ports used by .env.example.
# Needs PostgreSQL 16, PgBouncer and Redis installed on the machine. Usage: local-services.sh start|stop
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
data="${TI_LOCAL_DIR:-/tmp/tradeintel-services}"
pgbin="${PG_BIN:-/usr/lib/postgresql/16/bin}"
set -a; . "$root/.env"; set +a

# PostgreSQL and PgBouncer refuse to run as root, so drop to the postgres user when we are root.
as_pg() { if [ "$(id -u)" = 0 ]; then runuser -u postgres --preserve-environment -- "$@"; else "$@"; fi; }

start() {
  mkdir -p "$data"/{run,redis-state,redis-cache}
  if [ "$(id -u)" = 0 ]; then chown -R postgres "$data"; fi
  export HOME="$data"
  cd "$data"
  cp "$root/infrastructure/docker/postgres/10-roles.sh" "$root/infrastructure/docker/pgbouncer/entrypoint.sh" "$data/run/"
  fresh=0
  if [ ! -d "$data/pg" ]; then
    as_pg "$pgbin/initdb" -D "$data/pg" -U postgres --encoding=UTF8 --locale=C.UTF-8 --auth-local=trust --auth-host=scram-sha-256 >/dev/null
    fresh=1
  fi
  as_pg "$pgbin/pg_ctl" -D "$data/pg" -w -l "$data/pg.log" \
    -o "-p 55432 -k $data/run -c listen_addresses=127.0.0.1 -c max_connections=200" start >/dev/null
  if [ "$fresh" = 1 ]; then
    for db in "$TI_DB_NAME" "${TI_DB_NAME}_test"; do
      PGHOST="$data/run" PGPORT=55432 TI_DB_NAME="$db" as_pg sh "$data/run/10-roles.sh" >/dev/null
    done
  fi
  export PGBOUNCER_RUNTIME_DIR="$data/run/pgb" PGBOUNCER_UPSTREAM_HOST=127.0.0.1 PGBOUNCER_UPSTREAM_PORT=55432 \
    PGBOUNCER_LISTEN_ADDR=127.0.0.1 PGBOUNCER_LISTEN_PORT=56432 \
    PGBOUNCER_EXTRA_DB="${TI_DB_NAME}_test"
  as_pg sh "$data/run/entrypoint.sh" >"$data/pgbouncer.log" 2>&1 &
  for kind in state:56379 cache:56380; do
    sh "$root/infrastructure/docker/redis/config.sh" "${kind%:*}" | redis-server - --port "${kind#*:}" --bind 127.0.0.1 \
      --dir "$data/redis-${kind%:*}" --daemonize yes --pidfile "$data/redis-${kind%:*}.pid" >/dev/null
  done
  echo "Started PostgreSQL :55432, PgBouncer :56432, Redis :56379 and :56380"
}
stop() {
  for pid in "$data/run/pgb/pgbouncer.pid" "$data/redis-state.pid" "$data/redis-cache.pid"; do
    if [ -s "$pid" ]; then kill "$(cat "$pid")" 2>/dev/null || true; fi
  done
  if [ -d "$data/pg" ]; then as_pg "$pgbin/pg_ctl" -D "$data/pg" -m fast stop >/dev/null 2>&1 || true; fi
  echo "Stopped. Data is kept in $data; delete that folder yourself to start clean."
}
case "${1:-}" in
  start) start ;;
  stop) stop ;;
  *) echo "usage: $0 start|stop" >&2; exit 2 ;;
esac
