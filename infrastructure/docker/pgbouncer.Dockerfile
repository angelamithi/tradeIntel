# Build context: repository root.
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends pgbouncer && rm -rf /var/lib/apt/lists/*
COPY infrastructure/docker/pgbouncer/entrypoint.sh /entrypoint.sh
USER postgres
ENV PGBOUNCER_RUNTIME_DIR=/tmp/pgbouncer
EXPOSE 6432
HEALTHCHECK --interval=30s --timeout=3s CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/6432"]
CMD ["sh", "/entrypoint.sh"]
