# Build context: repository root. PostgreSQL with pgBackRest, for encrypted backups (docs/adr/0034).
FROM postgres:16-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends pgbackrest && rm -rf /var/lib/apt/lists/* \
  && install -d -o postgres -g postgres -m 700 /backup /var/log/pgbackrest /restore
COPY --chmod=755 infrastructure/docker/postgres/10-roles.sh /docker-entrypoint-initdb.d/10-roles.sh
COPY --chmod=755 infrastructure/docker/postgres/backup.sh /usr/local/bin/ti-backup
USER postgres
HEALTHCHECK --interval=30s --timeout=3s CMD ["pg_isready", "-q", "-U", "postgres"]
