# Build context: repository root. No program, only the files that a server needs beside the images: Compose, monitoring
# and the start scripts. It is signed like the others, so a server takes nothing that did not come out of a release.
FROM scratch
COPY compose.yaml compose.server.yaml /srv/
COPY infrastructure/docker/redis /srv/infrastructure/docker/redis
COPY infrastructure/observability /srv/infrastructure/observability
COPY infrastructure/deploy /srv/infrastructure/deploy
# Never started
USER 65534
CMD ["none"]
