# Connections: tax authority and payments

**Only sandboxes exist.** They answer inside TradeIntel, contact nobody, and are refused in production (`TI_ENV=production`).

## Tax authority
`integrations/fiscal.py` has the interface, `connections/fiscal.py` the queue. When a connection is on, each invoice and credit note is queued in the transaction that issues it. The worker sends it outside any transaction; failures of the network are repeated by the outbox (six times, with growing pauses), refusals wait for a person. A credit note goes only after its invoice was accepted. **A sandbox answer is never written on an invoice.**

### Before a real eTIMS adapter
1. Choose the route: system to system (OSCU or VSCU) by TradeIntel or through a certified integrator, or keep entering the number by hand as now.
2. Onboard at KRA, take the current specification from KRA itself, and pass its certification with its test environment. TradeIntel has not started this.
3. Then write the adapter: one fixed host, its credentials encrypted like other secrets, `is_sandbox = False`, a number that the authority recognises when a document is sent twice, the signature and QR code on the PDF, and stock reporting if the specification asks for it.
4. Have an accountant check codes, rounding and credit notes against real answers.

## Payments of customers
`integrations/payments.py` has the message and its signature, `connections/payments.py` the rest. A message counts only with a fresh signature (five minutes). Every refusal looks the same. The same transaction is stored once. The worker records a payment only if the payer named an invoice or order; the rest waits under Money, Reported payments. It acts in the name of the person who made the connection and stops when that person may no longer record payments.

### Before a real M-Pesa adapter
Daraja does not sign its callbacks. So an adapter must not believe one: it has to (1) use an address with a secret part, (2) accept only Safaricom's published addresses, and (3) ask Safaricom for the transaction before anything is recorded. It needs a shortcode, an account at Daraja and the owner's approval. A bank feed is a separate adapter; CSV import works without one.

## When something is wrong
| Sign | Do |
|---|---|
| Secret may be known to others | Close the connection, add a new one, give the new secret to the provider. Check payments recorded since |
| "Codes are missing" | Enter the codes under Connections, then *Send again* |
| Many messages without a customer | Payers do not type the invoice number. Print it on the paybill instructions |
| Metric `ti_outbox_events_total{result="dead"}` rises | The provider did not answer six times. *Send again* after it is back |
