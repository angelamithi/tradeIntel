#!/bin/bash
# Tries infrastructure/deploy/ti-release for real on this machine, with a registry and signatures of its own:
# first installation, a release that changes the database, one that does not start, going back, images that nobody
# signed. Needs Docker, cosign, openssl and the images tradeintel-*:dev (make up builds them). Ports 80, 443, 5000.
set -euo pipefail
for tool in docker cosign openssl curl; do command -v "$tool" >/dev/null || { echo "$tool is needed" >&2; exit 1; }; done
root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
export TI_HOME="$work/home" TI_CONF="$work/conf" COSIGN_PASSWORD="" TI_WAIT="${TI_WAIT:-150}"
registry=localhost:5000
release="$root/infrastructure/deploy/ti-release"
fail() { echo "FAILED: $1" >&2; tail -20 "$work/out" >&2; exit 1; }
ok() { echo "ok: $1"; }
cleanup() {
  docker ps -aq --filter label=com.docker.compose.project=tradeintel | xargs -r docker rm -f >/dev/null
  docker volume ls -q --filter label=com.docker.compose.project=tradeintel | xargs -r docker volume rm >/dev/null
  docker rm -f ti-registry >/dev/null 2>&1 || true
}
if [ -n "$(docker volume ls -q --filter label=com.docker.compose.project=tradeintel)" ]; then
  echo "There is a stack named tradeintel with data here. This test would delete it, so it does not start." >&2; exit 1
fi
trap cleanup EXIT

docker run -d --name ti-registry -p 127.0.0.1:5000:5000 "${REGISTRY_IMAGE:-registry:3}" >/dev/null
for _ in $(seq 1 30); do curl -sf "http://$registry/v2/" >/dev/null && break; sleep 1; done
mkdir -p "$TI_HOME/acme" "$TI_CONF"/{certs,observability-secrets}
(cd "$work" && cosign generate-key-pair && cosign signing-config create --out no-log.json) >/dev/null 2>&1
printf '%s\n' "--key=$work/cosign.pub" --insecure-ignore-tlog=true --allow-insecure-registry >"$TI_CONF/cosign.args"
echo "$registry/tradeintel" >"$TI_CONF/registry"
# A certificate authority for this test only
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=Test CA" -keyout "$work/ca.key" -out "$TI_CONF/smoke-ca.pem" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=shop.example" -keyout "$TI_CONF/certs/tls.key" -out "$work/tls.csr" 2>/dev/null
printf 'subjectAltName=DNS:shop.example\nbasicConstraints=CA:FALSE' >"$work/ext"
openssl x509 -req -in "$work/tls.csr" -CA "$TI_CONF/smoke-ca.pem" -CAkey "$work/ca.key" -CAcreateserial -days 2 -extfile "$work/ext" \
  -out "$TI_CONF/certs/tls.crt" 2>/dev/null
chmod 644 "$TI_CONF/certs/tls.key"
# Settings as on a server: production refuses sandboxes, plain HTTP and weak passwords
(mkdir "$work/env" && cp "$root/.env.example" "$work/env/" && mkdir "$work/env/scripts" && cp "$root/scripts/gen_env.py" "$work/env/scripts/" && python3 "$work/env/scripts/gen_env.py" >/dev/null)
sed -e 's/^TI_ENV=.*/TI_ENV=production/; s#^TI_PUBLIC_WEB_URL=.*#TI_PUBLIC_WEB_URL=https://shop.example#; s#^TI_ALLOWED_ORIGINS=.*#TI_ALLOWED_ORIGINS=https://shop.example#' \
  -e 's/^TI_COOKIE_SECURE=.*/TI_COOKIE_SECURE=true/; s/^TI_AI_PROVIDER=.*/TI_AI_PROVIDER=off/; s/^TI_MAIL_BACKEND=.*/TI_MAIL_BACKEND=smtp/; s/^TI_SMTP_STARTTLS=.*/TI_SMTP_STARTTLS=true/' \
  -e '/^REDIS_ADMIN_PASSWORD/d; /^TI_REDIS_/d; /^TI_MIGRATION/d; /^TI_SEED/d' "$work/env/.env" >"$TI_CONF/tradeintel.env"
echo "WEB_SERVER_NAME=shop.example" >>"$TI_CONF/tradeintel.env"
docker build -q -f "$root/infrastructure/docker/deploy.Dockerfile" -t tradeintel-deploy:dev "$root" >/dev/null

publish() { # local image, name -> reference by digest
  docker tag "$1" "$registry/tradeintel/$2:x" && docker push -q "$registry/tradeintel/$2:x" >/dev/null
  docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$registry/tradeintel/$2:x" | grep "^$registry/tradeintel/$2@" | tail -1
}
sign() { cosign sign --key "$work/cosign.key" --signing-config "$work/no-log.json" --allow-insecure-registry --yes "$1" >/dev/null 2>&1; }
make_release() { # commit, backend image, file, [unsigned]
  local ref; echo "RELEASE=$1" >"$3"
  for pair in "BACKEND $2 backend" "WEB tradeintel-web:dev web" "PGBOUNCER tradeintel-pgbouncer:dev pgbouncer" \
    "POSTGRES tradeintel-postgres:dev postgres" "DEPLOY tradeintel-deploy:dev deploy"; do
    read -r var image name <<<"$pair"
    ref="$(publish "$image" "$name")"
    if [ "$var" != BACKEND ] || [ "${4:-}" != unsigned ]; then sign "$ref"; fi
    echo "${var}_IMAGE=$ref" >>"$3"
  done
}
run() { "$release" "$@" >"$work/out" 2>&1; }
sql() { docker exec tradeintel-postgres-1 psql -U postgres -d tradeintel -Atc "$1"; }
answers() { curl -sS --noproxy shop.example --cacert "$TI_CONF/smoke-ca.pem" --resolve shop.example:443:127.0.0.1 -o /dev/null -w '%{http_code}' https://shop.example/health/ready; }

make_release aaaaaaa1 tradeintel-backend:dev "$work/a"
run deploy <"$work/a" || fail "the first installation"
[ "$(answers)" = 200 ] || fail "nothing answers"
sql "CREATE TABLE kept (n int); INSERT INTO kept VALUES (42)" >/dev/null
ok "first installation with production settings and TLS"

printf 'FROM tradeintel-backend:dev\nCOPY next.py /srv/migrations/versions/9999_next.py\n' >"$work/b.Dockerfile"
head="$(docker run --rm tradeintel-backend:dev alembic heads 2>/dev/null | awk '{print $1}')"
cat >"$work/next.py" <<P
from alembic import op
revision, down_revision, branch_labels, depends_on = "9999", "$head", None, None
def upgrade(): op.execute("ALTER TABLE announcements ADD COLUMN later text")
def downgrade(): raise NotImplementedError
P
docker build -q -f "$work/b.Dockerfile" -t ti-next "$work" >/dev/null
make_release bbbbbbb2 ti-next "$work/b"
run deploy <"$work/b" || fail "a release that changes the database"
[ "$(sql 'SELECT version_num FROM alembic_version')" = 9999 ] || fail "the change was not made"
[ "$(sql 'SELECT count(*) FROM system_checks WHERE name = '"'backup'")" = 1 ] || fail "no backup was made before the change"
ok "next release: backup first, then the change of the database"

printf 'FROM ti-next\nCMD ["sh", "-c", "exit 3"]\n' | docker build -q -t ti-broken - >/dev/null
make_release ccccccc3 ti-broken "$work/c"
if run deploy <"$work/c"; then fail "a broken release was accepted"; fi
grep -q "bbbbbbb2 is running again" "$work/out" || fail "it did not go back by itself"
[ "$(answers)" = 200 ] || fail "nothing answers after going back"
ok "a release that does not start: back to the one before by itself"

run rollback || fail "going back by hand"
[ "$(basename "$(readlink "$TI_HOME/current")")" = aaaaaaa1 ] && [ "$(sql 'SELECT n FROM kept')" = 42 ] || fail "wrong release or lost data"
[ "$(answers)" = 200 ] || fail "nothing answers after going back by hand"
ok "back by hand: older program on the newer database, nothing lost"

printf 'FROM tradeintel-backend:dev\nLABEL x=foreign\n' | docker build -q -t ti-foreign - >/dev/null
make_release ddddddd4 ti-foreign "$work/d" unsigned
if run deploy <"$work/d"; then fail "an image without signature was accepted"; fi
grep -q "no valid signature" "$work/out" || fail "refused for another reason"
sed 's#localhost:5000/tradeintel#evil.example/tradeintel#' "$work/a" >"$work/e"; sed -i 's/aaaaaaa1/eeeeeee5/' "$work/e"
if run deploy <"$work/e"; then fail "a foreign registry was accepted"; fi
if (cat "$work/a"; echo 'TI_ENV=development') | run deploy; then fail "a setting was slipped in"; fi
if (sed 's/aaaaaaa1/fffffff6/' "$work/a"; echo 'BACKEND_IMAGE=x;id') | run deploy; then fail "a command was slipped in"; fi
make_release 9999999a tradeintel-backend:dev "$work/g"
sed -i -E "s#^WEB_IMAGE=.*#WEB_IMAGE=$(grep ^DEPLOY_IMAGE= "$work/g" | cut -d= -f2)#" "$work/g" # A signed image in the wrong place
if run deploy <"$work/g"; then fail "a release with the wrong image was accepted"; fi
[ "$(basename "$(readlink "$TI_HOME/current")")" = aaaaaaa1 ] && [ "$(answers)" = 200 ] || fail "a refused release changed something"
ok "refused: no signature, another registry, extra lines"
"$release" status | head -3
