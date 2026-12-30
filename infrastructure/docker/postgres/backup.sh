#!/bin/bash
# Encrypted backups of the whole database server, and proof that they can be read back.
#   backup.sh init | full | diff | verify | restore-test | loop
#   backup.sh restore [--repo N] [--to "2026-12-29 10:40:50+00"]     replaces the live data, see the runbook
# Runs as the user postgres next to the server: it needs its socket and its data folder. pgBackRest is configured
# by PGBACKREST_* variables (compose.yaml). A success is written to system_checks, where the alerts look.
set -euo pipefail
: "${PGBACKREST_STANZA:?}" "${PGBACKREST_PG1_PATH:?}" "${PGBACKREST_REPO1_CIPHER_PASS:?}" "${TI_DB_NAME:?}"
export PGUSER=postgres PGHOST="${PGBACKREST_PG1_SOCKET_PATH:-/var/run/postgresql}" PGPORT="${PGBACKREST_PG1_PORT:-5432}"
scratch="${RESTORE_DIR:-/restore}"

note() { # name, detail as JSON
  local detail="${2:-}"
  if [ -z "$detail" ]; then detail='{}'; fi
  psql -qX -v ON_ERROR_STOP=1 -v n="$1" -v d="$detail" -d "$TI_DB_NAME" <<'SQL'
INSERT INTO system_checks (name, ok_at, detail) VALUES (:'n', now(), :'d'::jsonb)
ON CONFLICT (name) DO UPDATE SET ok_at = excluded.ok_at, detail = excluded.detail;
SQL
}

# pgBackRest sends the log to every repository, but makes and checks a backup only in one of them unless it is told.
repos() { compgen -v | sed -nE 's/^PGBACKREST_REPO([0-9]+)_(TYPE|PATH)$/\1/p' | sort -nu; }

# After a restore a repository may know another server, one that ran on this machine for a moment before.
init() { { pgbackrest stanza-create || pgbackrest stanza-upgrade; } && pgbackrest check; }

# Reads every file in the repository and compares its checksum. The command ends with 0 whatever it finds, so its
# words have to be read.
verify() {
  local found repo
  for repo in $(repos); do
    found=$(pgbackrest --repo="$repo" verify --output=text) || return 1
    if grep -qE "status: (error|invalid)|invalid: [1-9]|missing: [1-9]" <<<"$found"; then
      echo "repository $repo: $found" >&2
      return 1
    fi
  done
}

backup() { # full|diff
  local repo
  for repo in $(repos); do pgbackrest --repo="$repo" backup --type="$1"; done
  verify
  if [ "$1" = full ]; then note backup_full; fi
  note backup
  echo "backup $1 is done and verified in $(repos | wc -l) place(s)"
}

# Restores the newest backup and all of the log into an empty folder, starts a server on it that nobody can reach,
# and looks into it. The live server is not touched.
restore_test() {
  local repo
  for repo in $(repos); do restore_from "$repo"; done
}

restore_from() { # repository
  local data="$scratch/data" run="$scratch/run" started ended lag tables tenants version bin limits
  bin="$(pg_config --bindir 2>/dev/null || echo /usr/lib/postgresql/16/bin)"
  if [ -s "$data/postmaster.pid" ]; then "$bin/pg_ctl" -D "$data" -m immediate stop >/dev/null || true; fi
  rm -rf "$data" "$run"
  mkdir -p -m 700 "$data" "$run"
  # What is written now has to be in the copy.
  psql -qXAt -d "$TI_DB_NAME" -c "SELECT pg_switch_wal()" >/dev/null
  pgbackrest check >/dev/null
  started=$(date +%s)
  pgbackrest --repo="$1" restore --pg1-path="$data" --archive-mode=off
  # Recovery refuses to run with smaller limits than those of the live server.
  limits=$(psql -qXAt -d "$TI_DB_NAME" -c "SELECT string_agg(format('-c %s=%s', name, setting), ' ') FROM pg_settings
    WHERE name IN ('max_connections', 'max_worker_processes', 'max_wal_senders', 'max_prepared_transactions',
                   'max_locks_per_transaction')")
  "$bin/pg_ctl" -D "$data" -w -t "${RESTORE_TIMEOUT:-3600}" -l "$scratch/server.log" \
    -o "-c listen_addresses='' -c unix_socket_directories='$run' -p 5999 -c archive_mode=off $limits" start >/dev/null
  look() { psql -h "$run" -p 5999 -qXAt -v ON_ERROR_STOP=1 -d "$TI_DB_NAME" -c "$1"; }
  until [ "$(look 'SELECT pg_is_in_recovery()')" = f ]; do sleep 1; done
  ended=$(date +%s)
  version=$(look "SELECT version_num FROM alembic_version")
  tenants=$(look "SELECT count(*) FROM tenants")
  tables=$(look "SELECT count(*) FROM pg_class WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace")
  # The scheduler writes every minute, so the newest entry shows how much would be lost.
  lag=$(look "SELECT coalesce(round(extract(epoch FROM to_timestamp($started) - max(ok_at))), -1) FROM system_checks WHERE name LIKE '%worker'")
  # Reads every row of every table, so that damage shows
  "$bin/pg_dump" -h "$run" -p 5999 -d "$TI_DB_NAME" -Fc --no-sync -f /dev/null
  "$bin/pg_ctl" -D "$data" -m fast stop >/dev/null
  rm -rf "$data" "$run" "$scratch/server.log"
  if [ "$version" != "$(psql -qXAt -d "$TI_DB_NAME" -c 'SELECT version_num FROM alembic_version')" ]; then
    echo "the copy has another version of the schema: $version" >&2
    exit 1
  fi
  note restore_test "{\"seconds\": $((ended - started)), \"lost_seconds\": $lag, \"tables\": $tables, \"tenants\": $tenants, \"repository\": $1}"
  echo "repository $1: restored in $((ended - started)) s: schema $version, $tables tables, $tenants organisations, $lag s would be lost"
}

# Replaces the data of the live server, which has to be stopped. Copy the volume away before this.
restore() {
  local args=() to="" repo=1
  while [ $# -gt 0 ]; do
    case "$1" in
      --repo) repo="${2:?number of the repository}"; shift 2 ;;
      --to) to="${2:?a moment, with its time zone}"; shift 2 ;;
      *) echo "unknown: $1" >&2; exit 2 ;;
    esac
  done
  if [ -n "$to" ]; then
    [[ "$to" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}\ [0-9:.]+[+-][0-9]{2}$ ]] || { echo "write it like 2026-12-29 10:40:50+00" >&2; exit 2; }
    args=(--type=time --target="$to" --target-action=promote)
  fi
  if psql -qXAt -d postgres -c "SELECT 1" >/dev/null 2>&1; then echo "PostgreSQL is running: stop it first" >&2; exit 1; fi
  # Looked at before anything is deleted
  pgbackrest --repo="$repo" info --output=text | grep -q "full backup" || { echo "no backup in repository $repo" >&2; exit 1; }
  find "$PGBACKREST_PG1_PATH" -mindepth 1 -delete
  pgbackrest --repo="$repo" restore "${args[@]}"
  echo "restored from repository $repo. Start postgres; it reads the log until ${to:-the end}"
}

# Sunday a full backup and a trial restore, other days the changes. One failure does not stop the next day.
loop() {
  until psql -qX -d "$TI_DB_NAME" -c "SELECT 1 FROM system_checks LIMIT 1" >/dev/null 2>&1; do sleep 5; done
  init || echo "init failed" >&2
  for repo in $(repos); do
    if ! pgbackrest --repo="$repo" info --output=text | grep -q "full backup"; then "$0" full || echo "first backup failed" >&2; break; fi
  done
  while true; do
    now=$(date +%s)
    next=$(date -d "today ${BACKUP_AT:-01:17}" +%s)
    if [ "$next" -le "$now" ]; then next=$(date -d "tomorrow ${BACKUP_AT:-01:17}" +%s); fi
    sleep $((next - now)) & wait $!
    if [ "$(date +%u)" = 7 ]; then
      "$0" full && "$0" restore-test || echo "backup or restore failed" >&2
    else
      "$0" diff || echo "backup failed" >&2
    fi
  done
}

case "${1:-}" in
  init) init ;;
  full | diff) backup "$1" ;;
  verify) verify ;;
  restore-test) restore_test ;;
  restore) shift; restore "$@" ;;
  loop) trap 'exit 0' TERM INT; loop ;;
  *) echo "usage: $0 init|full|diff|verify|restore-test|restore|loop" >&2; exit 2 ;;
esac
