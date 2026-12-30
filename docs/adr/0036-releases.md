# ADR-0036: Signed releases that take themselves back

- Status: Accepted. Completes ADR-0011
- Date: 2026-12-29

## Decision
- A release is a list of five digests: four images and one that holds only files (Compose, monitoring, start scripts). GitHub builds, scans and signs them. **A server takes nothing that was not signed by our workflow on `main`.**
- The deployment key starts one program on the server, `ti-release`, and nothing else: no shell, no forwarding, no other command.
- `ti-release` checks the signatures, makes a backup, changes the database, starts, and looks at the result from outside. If that fails, it goes back to the release before by itself.
- **The structure of the database never goes back.** An older program has to work with the newer structure. So a migration only adds; what is no longer used is removed one release later (expand, then contract).
- Staging and production are separate servers, set up by the same Ansible roles. Production needs a person who approves in GitHub.
- Ubuntu's own packages for Docker, so that security updates install themselves.
- Containers can reach only web, mail and name services outside. The metadata service of the provider and private networks are closed to them.

## Consequences
- A release interrupts the service for about 20 seconds, measured on a small machine. Longer when the change of the database takes long. Offline surveys do not notice.
- A stolen deployment key can install an older signed release at worst. Whoever can write to `main` can release: protect that branch.
- One server is a single point of failure. 99.9 % cannot be promised with it.

## Alternatives considered
Building on the server: needs source code and build tools there. Watching a registry (Watchtower and similar): needs no key, but nobody decides when. Blue and green: twice the memory, and the database is shared anyway.
