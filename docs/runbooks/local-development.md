# Local development

## With Docker
```bash
make env        # writes .env with random secrets
make up         # http://localhost:5173
set -a; . ./.env; set +a
docker compose run --rm -e TI_MIGRATION_DATABASE_URL="postgresql+psycopg://ti_owner:${TI_DB_OWNER_PASSWORD}@postgres:5432/tradeintel" \
  -e TI_SEED_PASSWORD -e TI_SEED_TOTP_SECRET api python -m app.cli seed
```
The images were only built on stand-ins for the official base images so far (see `PROGRESS.md`), so treat the first run as a test.

## Without Docker
Needs PostgreSQL 16, PgBouncer, Redis, Python 3.12+ with uv, Node 22+.
```bash
make env install services migrate seed
make api        # each of these in its own terminal
make worker
make beat
make web        # http://localhost:5173
```

## Seeded people
The password is `TI_SEED_PASSWORD` in `.env`. `make totp` prints the code for people with two-step sign-in. Each code
works once, so wait for the next one if you sign in twice within 30 seconds.

| Email | Role | Code |
|---|---|---|
| platform.admin@tradeintel.example | Platform administrator | yes |
| owner@savanna.example, owner@lakeside.example | Tenant owner | yes |
| admin@... | Tenant administrator | yes |
| auditor@... | Auditor | yes |
| accounts@... | Accountant | yes |
| marketer@, supervisor@, procurement@, warehouse@, attendant@, sales@ | Matching default role | no |
| branch@... | Custom "Branch lead", limited to branch NBO | no |
| grace.shared@consultants.example | Auditor at Savanna, field marketer at Lakeside | yes |

## Mail
The sandbox adapter writes messages to `.local/mail/*.eml` and sends nothing.

## Assistant
`TI_AI_PROVIDER=sandbox` runs a stand-in without a model. It shows fixed figures from the seeded records and calls nothing outside.
The worker has to run with the queue `ai`, as `make worker` does.

## Update from Phase 7
Add the new lines of `.env.example` to your `.env` (Redis, monitoring and backup passwords), put `ti_app:` before the password in both Redis addresses, run
`make stop services`, then `10-roles.sh` once as a superuser for the new role `ti_monitor`, then `make migrate`. With Docker the data folder of
PostgreSQL stays; make a dump first.

## Tests
```bash
make test                  # needs `make services`; uses the separate database tradeintel_test
make e2e                   # needs a running, seeded stack
```
Audit tables refuse deletion, so tests leave rows behind. To start clean, stop the services and delete the data folder
that `make stop` prints.
