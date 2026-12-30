# Review of Phases 0 and 1

2026-12-28. Reviewed against `SPECIFICATION.md`, `CLAUDE.md` and `PROGRESS.md` by reading the code, scanning (Semgrep with
the public rules, Trivy configuration scan, Bandit, pip-audit, npm audit, gitleaks, actionlint, hadolint) and fuzzing the
running API. For each suspected problem a test was written first. The author of the code also did this review, so it does
not replace an independent one.

## Findings
"Test" is the test in `backend/tests/integration/test_review_phase1.py` that failed before the fix.

| # | Area | Severity | Finding | Fix | Test |
|---|---|---|---|---|---|
| 1 | Authentication | High | Sign-in attempts were counted after the check, so guesses sent in parallel all passed the throttle | Count first, then check. Same for the password confirmation | r01 |
| 2 | Authentication | High | A login already past the password check opened a session that survived a password reset | Login holds a row lock on the user until its session is committed | r02 |
| 3 | Authentication | Medium | An MFA challenge from the old password stayed usable for 5 minutes after a reset | Challenge is bound to the password hash | r03 |
| 4 | Privacy, logging | High | Unhandled database errors would log bound values and failing rows: addresses, hashes | Values hidden; logs hold error type and code location only | r04 |
| 5 | Error handling | Medium | Text with NUL or broken surrogates gave a 500 | 422 | r05 |
| 6 | Authorisation | Medium | A disabled account kept access until its token expired | Checked on every tenant request | r06 |
| 7 | Transactions | Low | Refresh and rotation locked rows in opposite order and could deadlock | Same order. The test did not reproduce it before the fix | r07 |
| 8 | Escalation | Medium | An administrator about to be removed could leave an invitation open for an accomplice | Pending invitations of a suspended or removed member are revoked | r08 |
| 9 | Functional gap | Low | A mistyped owner address could not be corrected | Renewal from the console, refused once anyone has joined | r09 |
| 10 | Operations | Medium | An old encryption key could never be retired | `reencrypt-secrets` command | r10 |
| 11 | Operations | Medium | Nobody could help someone who lost phone and recovery codes | Operator command. Not a tenant function, because an account can belong to several tenants | r11 |
| 12 | Privacy, scale | Low | Idempotency records, which contain responses, were kept forever | Deleted after 7 days | r12 |
| 13 | Performance | Low | Lists had no index for their sort order | Four indexes | r13 |
| 14 | Configuration | High | `TI_ENV` defaulted to development, so a forgotten variable would run production with sandbox mail and open API docs | No default | r15 |
| 15 | Functional gap | Medium | Trials never ended | Hourly job suspends them | r16 |
| 16 | CI | High | The browser test job used an option that `docker compose run` does not have, so it could never have passed | Removed | not run on GitHub yet |
| 17 | Scalability | Medium | Nginx limited all sign-in routes, including `/auth/me`, to 5 requests/s per address. An office or a mobile network shares one address | Strict limit only where secrets are submitted; wider general limit | Nginx run |
| 18 | Deployment | Medium | Nginx would keep the old address of a replaced API container | Compose restarts it | not run |
| 19 | Web security | Low | The HTTPS redirect used the Host header | Fixed server name | Nginx run |
| 20 | Frontend | Medium | A busy server during token refresh looked like being signed out | Distinguished from 401 | `tests/api.test.ts` |

## Areas without new findings
- **Tenant isolation:** no leak found. The existing tests were already confirmed to fail when RLS is removed.
- **Injection:** all SQL is parameterised. Semgrep's only hits are constant strings in a migration.
- **AI prompt injection and tool abuse:** not applicable at the time of this review, because there was no AI code. Phase 3 added it, see section 5 of the threat model.
- **Fuzzing:** 5,501 generated requests as tenant owner and platform administrator, no 5xx and no response outside the contract.
  Many were refused at authorisation or validation, as they should be, so this does not show that business logic is correct.

## Still open
Docker images never built, workflows never run on GitHub, no ZAP scan, no backup drill, no penetration test, no legal review.
These need infrastructure or people outside this environment. They do not block Phase 2 development. They do block launch.
