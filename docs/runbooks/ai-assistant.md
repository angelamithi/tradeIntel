# AI assistant

## Stop it for everyone, now
Platform console, Emergency switches, Stop. Running questions end at their next step. Without the console:
```sql
-- as ti_owner
UPDATE platform_switches SET enabled = false, reason = 'Incident' WHERE name = 'ai';
```
To cut the connection as well: `docker compose stop ai-worker`, then revoke the key at the provider.

## Stop it for one organisation
Its administrator turns it off under Settings, or suspend the organisation.

## Switch Gemini on (needs the owner's approval, see ADR-0018)
1. Contract, transfer abroad, model and budget are decided and recorded in the ADR.
2. Set `TI_AI_PROVIDER=gemini`, `TI_AI_MODEL`, `TI_AI_API_KEY` and `TI_AI_TRANSFER_REVIEWED=true`. Only `ai-worker` receives the key.
3. Limit the key at the provider to the Gemini API and to the server's address, and set a spending cap there too.
4. Allow outgoing connections from the `ai-worker` container only to `generativelanguage.googleapis.com` in the host firewall. **Not automated yet**; the code also uses no other address.
5. Run the evaluations and judge real answers in staging before any organisation turns it on.

## Rotate the key
Create a new key, change `.env`, `docker compose up -d ai-worker`, revoke the old key.

## It used much in an hour
Each organisation stops at its monthly budget by itself. AI requests in the console shows who. One person with hundreds of questions: ask them. All organisations at once: look for a loop, and stop the assistant until it is found.

## Look into something odd
- Refused tool calls: audit trail, action `ai.tool_denied`. Many of them point to injected instructions in surveys or product names.
- Cost: table `ai_usage` per organisation and month; metric `ti_ai_tokens_total`.
- A request: `ai_requests.trace` lists tools and outcomes, never content. Questions are private to the person who asked and are deleted after 90 days.
- Failed with `timed_out`: the AI worker is not running, or died.
