# Monitoring

```bash
docker compose --profile observability up -d
ssh -L 3000:127.0.0.1:3000 server     # then http://localhost:3000, user admin, GRAFANA_PASSWORD
```
Everything was run together in containers with the real programs on stand-in images, except Grafana. The console has the same checks under Health.

## Who gets the alerts
Nobody, until you choose. Write the address of a receiver into `infrastructure/observability/secrets/webhook_url` (the file is not in Git) and restart `alertmanager`. For mail instead,
replace `webhook_configs` in `alertmanager.yml` by `email_configs`. Then stop the worker for ten minutes and see whether the alert arrives.

**Also needed: a check from outside** that calls `https://your-domain/health/ready` every minute. A host that is down cannot report itself.

## Traces
Set `TI_OTLP_ENDPOINT=http://tempo:4318` and restart. In a line of the log, `trace_id` leads to the trace. A person who reports an error can give the number shown with it (`correlation_id`): search for it in Loki.

## What to do

### ApiDown
`docker compose ps`, then `docker compose logs --tail 100 api`. It does not start with wrong settings and says which. After a release: go back to the image before it.

### ManyErrors
Dashboard, "Slowest routes", and in Loki `{container=~".*api.*"} |= "unhandled_error"`. One route: a defect, consider the switch under Incidents. All routes: database or Redis, see PartDown.

### SlowAnswers
Which route? One: look for a long statement in its trace. All: "Database connections" and memory. A copy of all records or a trial restore can slow down a small machine for a while.

### RequestsTurnedAway
More requests at once than the API accepts. Raise `API_WORKERS`, and watch the connections of the database. One address with thousands of requests: block it at Nginx.

### PartDown
`database`: everything stops. Space on the disk? `docker compose logs postgres pgbouncer`. `redis_state`: nobody can sign in; restart it, sessions stay. `redis_cache`: only slower.

### TargetDown
Prometheus cannot reach a part. If it is an exporter, only the figures are missing.

### WorkerSilent
Mails, books or copies stop. `docker compose restart worker beat` (or `slow-worker`, `ai-worker`). Nothing is lost: work waits in the outbox. All three silent: `beat` is down.

### QueueStuck
The worker runs but an event does not move. Look for its error in the log of the worker. A mail server that does not answer is the usual cause.

### EventGivenUp
Console, Health. Remove the cause, then "Try again". Events that come back at once have the same cause.

### TasksFail
Log of the worker, name of the task. `accounting.post` for one organisation does not stop the others.

### DiskFull
What grows? `docker system df -v`. Usually the backup volume or logs. Never delete anything in the volume `postgres`. PostgreSQL stops when its disk is full.

### MemoryShort
`docker stats`. Restart what grew and write down which it was.

### ManyConnections
Something bypasses PgBouncer, or transactions stay open: `SELECT pid, usename, state, now() - xact_start FROM pg_stat_activity ORDER BY 4 DESC NULLS LAST`.

### StateRedisFull
When it is full, nobody can sign in. Raise `REDIS_STATE_MEMORY` and restart it. Then find out why: a flood of sign-ins, or a queue that no worker empties.
