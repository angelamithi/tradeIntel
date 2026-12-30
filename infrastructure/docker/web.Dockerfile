# Build context: repository root. Static frontend plus the reverse proxy.
FROM node:22-bookworm-slim AS build
WORKDIR /srv
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM nginx:stable-bookworm
COPY --from=build /srv/dist /srv/web
COPY infrastructure/nginx/ /opt/nginx-src/
RUN printf 'pid /tmp/nginx.pid;\nworker_processes auto;\nerror_log /dev/stderr warn;\nevents { worker_connections 2048; }\nhttp {\n  include /etc/nginx/mime.types;\n  access_log off;\n  client_body_temp_path /tmp/body;\n  proxy_temp_path /tmp/proxy;\n  fastcgi_temp_path /tmp/fastcgi;\n  uwsgi_temp_path /tmp/uwsgi;\n  scgi_temp_path /tmp/scgi;\n  gzip on;\n  gzip_types text/css application/javascript image/svg+xml;\n  include /tmp/conf/default.conf;\n}\n' >/etc/nginx/nginx.conf
USER nginx
EXPOSE 8080 8443
# Whether Nginx serves the frontend. In TLS mode port 8080 answers with a redirect, which is an answer too.
HEALTHCHECK --interval=30s --timeout=3s CMD ["curl", "-sSo", "/dev/null", "http://127.0.0.1:8080/"]
ENTRYPOINT []
CMD ["sh", "-c", "sh /opt/nginx-src/render.sh ${NGINX_MODE:-http} /tmp/conf && exec nginx -g 'daemon off;'"]
