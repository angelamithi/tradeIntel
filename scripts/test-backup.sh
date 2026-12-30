#!/bin/bash
# Tries the backup script on a database server of its own that is thrown away afterwards: backup, trial restore,
# a damaged backup, a wrong password, and going back to the moment before a mistake.
# Needs PostgreSQL 16 and pgBackRest. As root it changes to the user postgres.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
if [ "$(id -u)" = 0 ]; then
  install -d -o postgres -m 700 /tmp/ti-backup-test
  install -o postgres -m 755 "$root/infrastructure/docker/postgres/backup.sh" "$0" /tmp/ti-backup-test/
  cd /tmp
  exec runuser -u postgres -- env BACKUP_SH=/tmp/ti-backup-test/backup.sh bash /tmp/ti-backup-test/test-backup.sh
fi
script="${BACKUP_SH:-$root/infrastructure/docker/postgres/backup.sh}"
bin="${PG_BIN:-/usr/lib/postgresql/16/bin}"
work="$(mktemp -d)"
export TI_DB_NAME=trial PGUSER=postgres PGHOST="$work/run" PGPORT=55998 RESTORE_DIR="$work/restore" PG_COLOR=never
export PGBACKREST_STANZA=main PGBACKREST_PG1_PATH="$work/pg" PGBACKREST_PG1_PORT=$PGPORT \
  PGBACKREST_PG1_SOCKET_PATH="$work/run" PGBACKREST_REPO1_PATH="$work/repo" PGBACKREST_REPO1_CIPHER_TYPE=aes-256-cbc \
  PGBACKREST_REPO1_CIPHER_PASS="a-password-for-this-test-only" PGBACKREST_REPO1_RETENTION_FULL=2 \
  PGBACKREST_REPO2_PATH="$work/elsewhere" PGBACKREST_REPO2_CIPHER_TYPE=aes-256-cbc \
  PGBACKREST_REPO2_CIPHER_PASS="another-password-for-this-test" PGBACKREST_REPO2_RETENTION_FULL=2 \
  PGBACKREST_LOG_LEVEL_FILE=off PGBACKREST_LOG_LEVEL_CONSOLE=error PGBACKREST_LOCK_PATH="$work/lock" PGBACKREST_START_FAST=y
mkdir -p "$work"/{run,repo,elsewhere,lock,restore}
trap '"$bin/pg_ctl" -D "$work/pg" -m immediate stop >/dev/null 2>&1 || true; rm -rf "$work"' EXIT
q() { psql -qXAt -v ON_ERROR_STOP=1 -d trial -c "$1"; }
serve() {
  "$bin/pg_ctl" -D "$work/pg" -w -l "$work/pg.log" -o "-p $PGPORT -k $work/run -c listen_addresses='' -c max_connections=150 \
    -c archive_mode=on -c archive_command='pgbackrest archive-push %p'" start >/dev/null
}
fail() { echo "FAILED: $1" >&2; exit 1; }

"$bin/initdb" -D "$work/pg" -U postgres --auth-local=trust --auth-host=reject --data-checksums >/dev/null
serve
psql -qX -d postgres -c "CREATE DATABASE trial"
q "CREATE TABLE system_checks (name text PRIMARY KEY, ok_at timestamptz NOT NULL, detail jsonb NOT NULL)"
q "CREATE TABLE alembic_version (version_num text)" && q "INSERT INTO alembic_version VALUES ('0019')"
q "CREATE TABLE tenants AS SELECT g AS id, repeat('Mama Siri ', 20) AS name FROM generate_series(1, 5000) g"

"$script" init
"$script" full
"$script" diff
"$script" restore-test | tee "$work/said"
[ "$(grep -c "^repository [12]: restored" "$work/said")" = 2 ] || fail "not every place was tried"
[ "$(q "SELECT count(*) FROM system_checks WHERE name IN ('backup', 'backup_full', 'restore_test')")" = 3 ] || fail "successes are not written down"
[ -z "$(ls -A "$RESTORE_DIR")" ] || fail "the trial restore left data behind"
if grep -rq "Mama Siri" "$work/repo" "$work/elsewhere"; then fail "the backup is readable"; fi
if PGBACKREST_REPO1_CIPHER_PASS=wrong "$script" verify 2>/dev/null; then fail "a wrong password opens the backup"; fi
echo "ok: backup, trial restore, encryption"

cp -a "$work/repo" "$work/damaged"
file="$(find "$work/damaged/backup" -name '*.gz' -size +20k | head -1)"
printf 'xxxx' | dd of="$file" bs=1 seek=5000 conv=notrunc 2>/dev/null
if PGBACKREST_REPO1_PATH="$work/damaged" "$script" verify 2>/dev/null; then fail "damage was not noticed"; fi
echo "ok: a damaged backup is noticed"

moment="$(q "SELECT now()")"
sleep 1
q "DELETE FROM tenants"
q "SELECT pg_switch_wal()" >/dev/null
pgbackrest check
if "$script" restore --repo 2 2>/dev/null; then fail "a running server was replaced"; fi
"$bin/pg_ctl" -D "$work/pg" -m immediate -w stop >/dev/null
rm -rf "$work/pg" "$work/repo" && mkdir -m 700 "$work/pg" "$work/repo" # The machine with its backups is gone
touch "$work/pg/postmaster.pid" # As after a crash
if "$script" restore 2>/dev/null; then fail "an empty repository was accepted"; fi
[ -e "$work/pg/postmaster.pid" ] || fail "data was deleted although there is no backup"
"$script" restore --repo 2 --to "$moment"
serve
until [ "$(q 'SELECT pg_is_in_recovery()')" = f ]; do sleep 1; done
[ "$(q "SELECT count(*) FROM tenants")" = 5000 ] || fail "the rows did not come back"
"$script" init && "$script" full
echo "ok: back to the moment before the mistake from the second place, and backups go on in both"
