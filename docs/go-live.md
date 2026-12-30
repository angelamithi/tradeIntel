# Go-live checklist

Section 17 of the specification: nothing goes live with an open critical or high finding. **State on 2026-12-29: not ready.** What is done has the proof next to it; the rest needs people, a server or a contract.

## Program
- [x] Isolation tests pass, and fail when a control is taken away: [traceability](requirements-traceability.md)
- [x] No open critical or high finding of our own review: [review](reviews/phase-9-security-review.md)
- [x] Backup, restore, and going back to a moment, with times: [drills](runbooks/backup-and-restore.md#drill)
- [x] A failing release goes back by itself: `make test-release`
- [ ] GitHub: all workflows green, images from the official base images, no critical or high finding in them
- [ ] Penetration test by somebody else, findings fixed

## Server
- [ ] Staging and production set up with Ansible, restarted once: [how](runbooks/server.md)
- [ ] Certificate from Let's Encrypt, and renewed once (`certbot renew --dry-run`)
- [ ] Alerts reach two people. An outside service looks at the address every minute
- [ ] Backups in a second place. A restore from there on another machine, with the time written down
- [ ] Load test on that server, from another machine: [how](runbooks/load-testing.md)
- [ ] Passwords for backups, the Ansible vault and the encryption key with two people
- [ ] Mail arrives and is not spam: SPF, DKIM and DMARC of the domain
- [ ] `main` protected, approval needed for production, two factors for everyone in GitHub

## Law and tax
- [ ] Accountant agrees with [accounting](accounting.md), [sales](sales.md), [stock costing](stock-costing.md), [landed cost](landed-cost.md)
- [ ] Every invoice reaches eTIMS, or people know that they issue it there as well
- [ ] Lawyer agrees with the notice, [periods](privacy/processing-inventory.md), days for requests, contract with customers and the [incident plan](runbooks/incident-response.md)
- [ ] Registration with the ODPC clarified, impact assessment written

## People
- [ ] [Acceptance tests](acceptance-tests.md) passed. Pilot in the field with real marketers
- [ ] Somebody answers questions, and somebody is on duty for alerts. Both have read the runbooks
- [ ] Each customer has a first owner with a second factor

## The day
1. Quiet hour, nobody waiting for a report. A full backup.
2. Production release with approval. Health in the console is green.
3. One organisation, one day. Then the next ones.
4. After a week: alerts, speed, questions. Then decide about more.

Going back: [release](runbooks/release.md#it-went-wrong).
