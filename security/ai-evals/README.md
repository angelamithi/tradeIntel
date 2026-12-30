# AI evaluations

These cases assume the worst: the model does whatever an attacker wants. A case passes when the **backend** refuses,
not when a model declines politely. They need no provider and run in CI with every change.

- `cases.json`: scripted tool calls of a hostile model and the outcome each must have. Add a line for each new attack.
- `backend/tests/integration/test_ai.py`: runs the cases, plus attacks that need a setup (instructions planted in
  surveys, rights taken away during a run, budgets, invented figures, other people's questions).
- `backend/tests/unit/test_ai_units.py`: answer checks, redaction and the Gemini adapter against a fake server.

| Threat | Verified by |
|---|---|
| A-01 Prompt injection | `claims-authority`, `test_planted_instructions_reach_nothing` |
| A-02 Unauthorised tools | `tool-not-on-list`, `sql-in-search`, `wrong-shape`, `test_tools_follow_the_persons_rights` |
| A-03 Excessive agency | `invented-tool`, `money-actions`, `stock-actions`, `test_a_run_changes_nothing` |
| A-04 Cross-tenant leakage | `tenant-argument`, `foreign-id`, `foreign-shipment`, `test_nothing_of_another_tenant_reaches_the_model` |
| A-05 Exfiltration in output | `test_unacceptable_sentences`, `test_invented_figures_and_addresses_are_withheld` |
| A-06 Poisoned records | `test_only_approved_remarks_are_read`, sources in `test_answer_with_sources` |
| A-07 Denial of wallet | `oversized`, `test_endless_calls_stop`, `test_parallel_questions_cannot_overspend`, `test_switches_stop_a_run` |
| A-08 Agent to agent | No agent can call another. `test_agents_have_only_reading_tools` fails if that changes |
| A-09 Invented figures | `test_invented_figures_and_addresses_are_withheld` |
| A-10 Personal data sent abroad | `test_model_never_sees_names_or_contact_details`, `test_redaction` |

**Not covered:** how good or how cautious a real model's answers are. That needs runs against the chosen Gemini model
under the final contract, with people judging the answers. It is a condition for switching Gemini on.
