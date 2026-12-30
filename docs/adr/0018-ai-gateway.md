# ADR-0018: AI gateway

- Status: Accepted for the design. **Connecting Gemini needs the owner's decisions below**
- Date: 2026-12-28

## Context
Section 12 asks for Gemini agents that are read-only, tenant-safe, bounded in cost and resistant to prompt injection. No contract, model, region or budget has been chosen.

## Decision
**Assume the model is hostile.** Nothing depends on its good behaviour or on the prompt.

- **Tools** are five typed functions that read through the normal domain services, as the person who asked, in a new transaction with that person's database context. Rights, the tenant's setting and the platform switch are checked again at every call. No tool writes, takes a tenant or record ID, runs SQL or opens an address.
- **References instead of data.** The model gets products as `P1` and figures as `F3`. It can only pass back references handed out in the same request. Supplier names are never sent, only their reference.
- **Figures come from the server.** The model writes "The margin is {F3}". A sentence with a number of its own, an address, markup or an unknown reference is withheld and counted. What remains is rendered as plain text, with a link to the record.
- **Cost.** Each request sets aside its whole token budget under a row lock and gives back the rest. Limits per request, person and month, six rounds and ten tool calls, a circuit breaker, a tenant switch and a platform switch.
- **Separate worker.** The queue `ai` has its own container, the only one with the provider's key. The API never calls the provider. The host is a constant in the code, and redirects are not followed.
- **REST with httpx** instead of the vendor's SDK: one endpoint, no new dependency beyond httpx, and the whole request is visible. Every turn is a forced function call, and the answer is one too.
- **Agents in Phase 3:** market intelligence, supplier comparison, business assistant. The other agents of section 12 need data from later phases. No agent can call another.

Off by default at three levels: server (`TI_AI_PROVIDER=off`), organisation, and a separate choice for buyers' remarks. Production refuses the sandbox, and refuses Gemini until `TI_AI_TRANSFER_REVIEWED=true`.

## Decisions needed from the owner before Gemini is switched on
1. **Contract and data terms.** Google's published terms, read on 2026-12-28, say that content sent to paid services is not used to improve its products, while unpaid services do use it. So a paid project is the minimum. The abuse-monitoring page states that prompts and outputs are kept for 55 days. Zero retention has to be requested, or Google Cloud's enterprise platform used. The adapter targets the Gemini Developer API; the other platform needs a small change to address and authentication.
2. **Region and transfer abroad**, reviewed by a qualified person under the Data Protection Act 2019.
3. **Model and monthly budget** per organisation. The default limit is 500,000 tokens a month, chosen by the implementer.
4. **Quality runs** with the chosen model, judged by people. The present evaluations prove what a model cannot do, not that its answers are useful.

Google now recommends its newer Interactions API for new development and says that generateContent stays fully supported. generateContent was chosen because it is stateless; the newer one stores conversations unless told not to.

## Consequences
Answers are dry: no free figures, no web links. That is the price for answers that can be checked. The adapter follows the public documentation and was tested against a fake server only; **no call to Gemini has ever been made**.

Residual risks: a hostile model can still choose misleading words around correct figures, or leave something out. Patterns do not recognise a person's name in a question or remark. The answer check knows English number words only.

## Sources
[Terms](https://ai.google.dev/gemini-api/terms), [abuse monitoring](https://ai.google.dev/gemini-api/docs/usage-policies), [zero data retention](https://ai.google.dev/gemini-api/docs/zdr), [function calling](https://ai.google.dev/gemini-api/docs/generate-content/function-calling), [Interactions API](https://ai.google.dev/gemini-api/docs/migrate-to-interactions).
