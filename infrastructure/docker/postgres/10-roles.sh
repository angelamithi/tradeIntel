#!/bin/sh
# Creates the migration role, the runtime roles and one database, as a PostgreSQL superuser. What exists is kept,
# so it can be run again: after an update that brings a new role, or with another TI_DB_NAME (used for tests).
# Used by the container entrypoint (/docker-entrypoint-initdb.d) and by scripts/local-services.sh.
set -eu
: "${TI_DB_NAME:=tradeintel}"

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname postgres \
  -v db="$TI_DB_NAME" -v owner_pw="$TI_DB_OWNER_PASSWORD" -v auth_pw="$TI_DB_AUTH_PASSWORD" \
  -v app_pw="$TI_DB_APP_PASSWORD" -v platform_pw="$TI_DB_PLATFORM_PASSWORD" -v worker_pw="$TI_DB_WORKER_PASSWORD" \
  -v monitor_pw="$TI_DB_MONITOR_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE ti_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'owner_pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ti_owner') \gexec
SELECT format('CREATE ROLE ti_auth LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'auth_pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ti_auth') \gexec
SELECT format('CREATE ROLE ti_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'app_pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ti_app') \gexec
SELECT format('CREATE ROLE ti_platform LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'platform_pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ti_platform') \gexec
SELECT format('CREATE ROLE ti_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD %L', :'worker_pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ti_worker') \gexec
-- Statistics of the server for the metrics exporter. It cannot read a table.
SELECT format('CREATE ROLE ti_monitor LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS CONNECTION LIMIT 5 PASSWORD %L',
              :'monitor_pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ti_monitor') \gexec
GRANT pg_monitor TO ti_monitor;
SELECT format('CREATE DATABASE %I OWNER ti_owner', :'db')
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db') \gexec
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO ti_auth, ti_app, ti_platform, ti_worker, ti_monitor;
\connect :"db"
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO ti_owner;
SQL
