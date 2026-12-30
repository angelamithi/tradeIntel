# Load testing

Never on production. `tests/load/smoke.js` is a short look after each release on staging. This page is about the large test.

## How
1. A stack with room for 5 GB, with the settings of `compose.server.yaml`. For the API `TI_ACCESS_TOKEN_TTL_SECONDS=14400` and `TI_USER_RATE_LIMIT_PER_MINUTE=1000000`, for `web` `WEB_RATE_PER_ADDRESS=100000`,
   **because the test comes from one address**: otherwise Nginx refuses above 100 requests per second, as it should. Take these settings out afterwards.
2. `make seed`, then the data: 1,000 organisations, 20,000 people, 2.1 million prices. One minute, 1.3 GB. It switches off checks, so never where real data is.
   ```bash
   docker compose exec -T postgres psql -U postgres tradeintel -v tenants=1000 < tests/load/data.sql
   docker compose exec -T api python - 1000 < tests/load/sessions.py > sessions.json
   ```
3. From **another machine**: `BASE_URL=https://staging.example.com SESSIONS=../../sessions.json STEPS=100,250,500,1000 HOLD=300s k6 run tests/load/mix.js`

Each person opens a page about every ten seconds, six of ten are marketers, and every third page of a marketer is followed by a visit with a price. Each answer is checked to belong to the right organisation.

## Results
2026-12-29, **2 CPU and 8 GB for everything together**: PostgreSQL, Redis, API with two processes, workers, Nginx and k6 itself. 60 seconds for each step.

| People at the same time | Requests per second | Half of the answers within | 95 % within | 99 % within | Refused |
|---|---|---|---|---|---|
| 100 | 22 | 23 ms | 63 ms | 0.1 s | 0 |
| 200 | 43 | 25 ms | **104 ms** | 0.25 s | 0 |
| 300 | 63 | 39 ms | 0.58 s | 1.3 s | 0 |
| 500 | 86 | 1.4 s | 2.4 s | 2.7 s | 0 |
| 1,000 | 97 | 7.5 s | 12.6 s | 15 s | 5 % |

- **The objective of the specification, 1,000 people with 95 % under 300 ms, is not reached on this machine.** About 200 people are.
- No answer came from a wrong organisation, and there was no error other than "busy, try again".
- The time goes into Python, not into the database: about 13 ms of a CPU for a request, single statements under 0.2 ms. So it grows with CPUs, one API process for each (`API_WORKERS`).
- 1,000 people need about 215 requests per second, 2.5 times what this machine managed at its limit, and room to breathe. **Estimate, not measured: 8 CPU for the API and its neighbours, PostgreSQL on a machine of its own.** For a pilot 4 CPU are plenty.
- Posting to the books visits all 1,000 organisations every minute and takes 3 to 5 seconds of that minute.

One very large organisation, 200,000 visits with 600,000 prices in a year, single requests:

| Page | Time |
|---|---|
| Customers, visits, stock, search | 15 to 32 ms |
| Dashboard, ranking of 90 days, first time | 4.1 s, 2.0 to 3.2 s |
| The same within a minute | 16 ms |

## Sizing rule
Requests admitted per API process = `TI_DB_POOL_SIZE` + `db_max_overflow`. Others wait up to 10 seconds, then get a 503.
Do not raise admission above the pool size: that led to a deadlock once.
