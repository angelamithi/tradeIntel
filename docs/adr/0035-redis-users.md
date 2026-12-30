# ADR-0035: One Redis user for each purpose

- Status: Accepted. Extends ADR-0009
- Date: 2026-12-29

## Decision
| User | Keys | May |
|---|---|---|
| `ti_app` (state) | sessions, limits, sign-in steps, state of the AI provider | read, write, count |
| `ti_app` (cache) | `tenant:*` | read, write |
| `ti_queue` | `celery:*` | what a queue needs, no administration |
| `ti_monitor` | none | `PING`, `INFO` |

- The user without a name is off. Nobody can list keys, empty the database or read the configuration.
- The API does not know the password of the queue. A defect there cannot give work to the workers.
- Workers take no commands through the queue (`worker_enable_remote_control=False`, no gossip, mingle or heartbeat).
- The memory of the state is limited to 256 MB and nothing is dropped. An alert warns at 80 %.

## Consequences
- A new kind of key needs a line in `infrastructure/docker/redis/config.sh`. Tests use the same limited user, so they fail first.
- Connections are not encrypted. Redis listens only in the private network of one host. With several hosts TLS is needed.
