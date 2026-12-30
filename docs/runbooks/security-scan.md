# Security scan with OWASP ZAP

**Only against our own staging or a local stack.** The scan writes thousands of nonsense records and never belongs on production. The deployment workflow runs it after each release on staging.

```bash
export BASE_URL=http://localhost:5173 ZAP_OUT="$PWD/zap" ZAP_API_FILE="$PWD/zap/api.json"; mkdir -p zap
set -a; . ./.env; set +a
export ZAP_AUTH_HEADER_VALUE="Bearer $(python3 tests/security/token.py)"
python3 tests/security/spec.py "$ZAP_AUTH_HEADER_VALUE" < docs/api/openapi.json > zap/api.json   # real IDs
zap.sh -cmd -autorun "$PWD/tests/security/zap.yaml"                                              # about 15 minutes
python3 tests/security/check.py zap/zap.json "$ZAP_AUTH_HEADER_VALUE"                            # decides
```
- A session lasts 10 minutes and the scan longer: set `TI_ACCESS_TOKEN_TTL_SECONDS=2700` in `.env` of that stack. Ansible does so on staging. If the session ends too early, the scan fails and says so.
- ZAP reports many "SQL injections": our refusals name the field and so differ from each other. `check.py` sends each attack again and only leaves what was not refused or treated as an ordinary word. **Look at what it leaves by hand.**
- A finding may be added to `ACCEPTED` only with a reason in [the review](../reviews/phase-9-security-review.md).
- Afterwards start the seeded organisations anew.
