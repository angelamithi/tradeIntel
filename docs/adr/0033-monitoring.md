# ADR-0033: Monitoring on the same host, without personal data

- Status: Accepted
- Date: 2026-12-29

## Decision
- Prometheus, Alertmanager, Grafana, Loki, Alloy and Tempo as the Compose profile `observability`. Alloy instead of Promtail, which is no longer maintained.
- Metrics, logs and traces hold no name, address, value from a form or ID of an organisation or person. Routes are templates, SQL has placeholders, errors are named by their kind only.
- Checks report success. "It did not happen in time" is the alert, so a scheduler, worker or backup that dies silently is noticed. This covers workers, each kind of backup and trial restores.
- Each alert has a test (`alerts.test.yml`) and names a section of a runbook.
- Alloy reads log files instead of using the Docker socket, which would be as good as root.
- Traces are off unless `TI_OTLP_ENDPOINT` is set.

## Consequences
- **When the host is down, nobody is told by it.** An outside check of the address is needed before production (Phase 9).
- Alerts reach nobody until an address is set. That is the owner's choice of service.
