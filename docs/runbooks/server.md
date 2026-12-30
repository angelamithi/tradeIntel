# Setting up a server

Tried on a throwaway Ubuntu 24.04 system with systemd and SSH: setting up, a second run that changed nothing, three releases, going back, and what is closed. **Never tried: a real provider,
Let's Encrypt, a reboot.** Do staging first, and production only after staging has run for some days.

## What is needed
| | Staging | Production |
|---|---|---|
| Ubuntu 24.04, own public address | 2 CPU, 8 GB, 80 GB SSD | for a pilot 4 CPU, 16 GB, 200 GB SSD. [Measurements](load-testing.md#results) |
| Name in the DNS | staging.example.com | app.example.com |
| Mail service with SMTP and TLS | the same with another address | yes |
| Second place for backups | no | yes, at another provider |

## Steps
1. Order the server with an SSH key of your own. Point the name to it, IPv4 only (no AAAA record, the reason is in `compose.server.yaml`).
2. On your computer: `pip install ansible-core==2.22.1`, then in `infrastructure/ansible` copy the parts of `inventory/example.yml` to `inventory/staging/`. Make every password new: `openssl rand -hex 20`.
3. `ansible-vault encrypt inventory/staging/group_vars/all/vault.yml`. The password of the vault goes into the password manager of two people. Git leaves these folders out: keep them in a private repository of their own.
4. `ansible-playbook -i inventory/staging site.yml --ask-vault-pass`. **Keep your SSH session open and try a second one before you close it**, because root and passwords no longer work afterwards.
5. In GitHub, Settings, Environments: `staging` with the secrets `DEPLOY_KEY`, `DEPLOY_HOST`, `DEPLOY_HOST_KEY` (from `ssh-keyscan`, compared with the server), `SEED_PASSWORD`, `SEED_TOTP_SECRET`, and the variable `PUBLIC_URL`.
   `production` with the first three, and **"Required reviewers"**. Protect the branch `main`.
6. First release: [release.md](release.md). Then the [first administrator](security-operations.md#create-the-first-platform-administrator). On staging also the fictional organisations, with the password and TOTP secret from step 5:
   ```bash
   sudo ti-compose run --rm -e TI_MIGRATION_DATABASE_URL="postgresql+psycopg://ti_owner:...@postgres:5432/tradeintel" -e TI_SEED_PASSWORD=... -e TI_SEED_TOTP_SECRET=... api python -m app.cli seed
   ```
7. From another network: `nmap -Pn server` shows 22, 80 and 443 only. `https://www.ssllabs.com/ssltest` gives at least A.
8. Restart the server once and look whether everything comes back.

## Change a setting or a password
Change the inventory, run Ansible, then `sudo ti-compose up -d`. Passwords of the database have to be changed there first: [how](security-operations.md#rotate-a-database-password).

`ti-compose` is `docker compose` for the release that runs. The other runbooks say `docker compose`; on a server write `sudo ti-compose` instead.
