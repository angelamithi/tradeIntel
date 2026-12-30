# Security review before launch (Phase 9)

2026-12-29, by the author of the code. **This does not replace a penetration test by somebody else.** It followed the OWASP API Security Top 10 and the chapters of the ASVS, with the running
containers, not only the source. Findings of earlier phases are in `PROGRESS.md` and in the [first review](phase-1-review.md).

**Result: no open critical or high finding known to me.** What stays open is at the end.

## What was done
| Check | Extent | Result |
|---|---|---|
| OWASP ZAP 2.17.1, active scan, signed in as owner | All 363 addresses of the API, twice, the second time with real IDs in 133 places. About 130,000 requests | No server error, no confirmed finding. 283 claims of SQL injection were each repeated: 281 were refused before a look into the database, 2 were searches that found nothing, like any unknown word |
| Fuzzing with Schemathesis (Phase 8) | 61 new operations | No server error |
| Semgrep, public rules | 388 files, also deployment | Nothing real. The hits are Python style, SQL in migrations without input, and a program with fixed arguments |
| Trying to get around the deployment | [Release test](../runbooks/release.md), restricted SSH key on a throwaway server | Refused: unsigned image, other registry, extra settings, other commands, shell, forwarding, password, root |
| Network of the containers | From inside a container on that server | No way to the metadata service, private networks or mail port 25 |
| Load | 1,000 organisations at the same time, each answer compared with its organisation | No answer from another one |
| Isolation tests, hostile model, refusals removed one by one | `make test`, Phase 8 | Passed |

ZAP is weak at the thing that matters most here: whether one organisation can reach another. That is what the isolation tests are for.

## Findings of this review
| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | High for operation | **A second place for backups would have received the log but never a backup**, so nothing could have been restored from it, while everything looked fine | Each step now runs in every place. `make test-backup` loses the first and restores from the second |
| 2 | High for operation | The command in the runbook to restore could not write to the data | An own command that also refuses while the server runs and when there is no backup. Drill done |
| 3 | High for operation | In images without development packages, the workers could not start | Missing package added, checked in CI |
| 4 | Medium | The first ZAP scan was not signed in and still looked successful | The plan starts with a request that has to succeed |
| 5 | Medium | IPv6 visitors would all have looked like one address: one limit for all, wrong address in the activity log | IPv4 only |
| 6 | Medium | Nobody would have been told of attempts to gain rights, of outsiders, or of a runaway assistant. The specification asks for it | Three alerts with tests |
| 7 | Low | Under load, one line of the log in fourteen was glued to another and could not be read by machines | Written in one piece, with a test |
| 8 | Low | PostgreSQL ran with settings for a tiny machine | Settings for a server |

## Top 10 for APIs
| Risk | What stands against it | Proof |
|---|---|---|
| 1 Records of others | Row-level security in PostgreSQL, forced also for the owner of the tables; the tenant comes from the session, never from the request; scopes for branch, warehouse and own records | `test_rls.py`, `test_isolation_api.py`, tests per module. They fail when a control is removed |
| 2 Authentication | Argon2id, second factor, opaque tokens, rotation with detection of reuse, limits per account and address. A code works once | `test_auth.py`, `test_mfa.py`, first review |
| 3 Single fields | Answers have fixed shapes. Costs, contacts and margins are left out without the right. Unknown fields are refused | Tests per module |
| 4 Consumption | Limits per address, person, body, page and file; waiting instead of overload; statement timeouts; budget for the assistant | Load test: 503 instead of failure |
| 5 Functions | Each route names its right. A test walks through all routes | `test_route_guards.py` |
| 6 Sensitive processes | Two people for approvals, no exception for owners; steps can be repeated without a second effect | Tests per module |
| 7 Requests to other servers | Fixed hosts only, no redirects, firewall for containers | `ai/provider.py`, `integrations/`, server test |
| 8 Configuration | Production refuses to start with sandboxes, weak passwords or plain HTTP; strict headers; no description of the API in production | `unit/`, release test |
| 9 Inventory | One version, description generated and compared in CI | CI |
| 10 Answers of other services | Typed and checked, amounts compared, proof of origin before belief | `test_connections.py`, `security/ai-evals` |

## Accepted, with the reason
| What | Severity | Why, and until when |
|---|---|---|
| `style-src 'unsafe-inline'` | Low | Two libraries write styles for dialogs and messages. Scripts stay strict, and there is no place where people enter styles or HTML. Look again when the libraries allow a nonce with static files |
| CVE-2026-137940 in Pillow | Low | Needs functions and a file type that are not used. No fix exists yet |
| Drafts can be read in an unlocked browser | Medium | ADR-0014. The app will encrypt them |
| A stolen deployment key can install an older signed release | Medium | Its holder cannot run anything else. Every release is in `releases.log` |
| Whoever may write to `main` can release to staging | Medium | Protect the branch and ask for a review |
| No TLS between containers of one server | Low | Same machine. Needed with a second one |

## Not looked at
Real devices and the native app, the official base images, GitHub itself, a real provider for mail, storage, AI, tax or payments, social engineering, denial of service from many addresses.
