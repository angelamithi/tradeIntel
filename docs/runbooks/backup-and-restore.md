# Backup and restore

How it works and why: [ADR-0034](../adr/0034-backups.md). The script was tried for real on a local server (`make test-backup`): backup, trial restore, wrong password, damaged
file, going back to a moment, and losing the first of two places. The drill below ran in containers with 1.3 GB. **Not tried: storage like S3, a database of 50 GB.**

## Before the first real data
1. Write down `BACKUP_PASSWORD` in a password manager of two people. Without it no backup can be read, and nobody can help.
2. Set a second repository in another place, with a password of its own. On a server it goes into `vault_backup_repo2` of the inventory. Until then a lost machine means lost data.
   ```yaml
   vault_backup_repo2:
     PGBACKREST_REPO2_TYPE: s3
     PGBACKREST_REPO2_S3_ENDPOINT: ...
     PGBACKREST_REPO2_S3_REGION: ...
     PGBACKREST_REPO2_S3_BUCKET: ...
     PGBACKREST_REPO2_S3_KEY: ...
     PGBACKREST_REPO2_S3_KEY_SECRET: ...
     PGBACKREST_REPO2_PATH: /tradeintel
     PGBACKREST_REPO2_CIPHER_TYPE: aes-256-cbc
     PGBACKREST_REPO2_CIPHER_PASS: ...
     PGBACKREST_REPO2_RETENTION_FULL: 5
   ```
   Every backup, check and trial restore then runs in both places. **While the second place cannot be reached, PostgreSQL keeps its log**, so the disk fills up. The alert for late backups comes first.
3. Look at Health in the console. All four backup lines must say "Works".

## By hand
```bash
docker compose exec backup ti-backup full          # or: diff, verify, restore-test
docker compose exec backup pgbackrest info
```

## Drill
`restore-test` runs every Sunday. Four times a year a person should also do "Go back to a moment" on another machine and write down how long it took.

| Date | What | Time | Result |
|---|---|---|---|
| 2026-12-29 | Demonstration data, 138 tables, on the development machine | 2 s to restore | 4 s would have been lost. After a mistake all rows came back |
| 2026-12-29 | 1,002 organisations, 2.1 million prices, 1.3 GB, in containers, while 100 people worked. All containers killed, data and first repository deleted, restored from the second | **77 s until people could work**, 18 s of it restoring | **31 s lost**, 64 visits. At most five minutes, because the log is sent at least that often |

The objectives of the specification are 15 minutes of loss and 2 hours. Ordering and setting up a new server, finding the passwords and changing the DNS come on top and were not measured.

## Go back to a moment
For a mistake such as a wrong migration. **Everything after that moment is lost for all organisations**, so first ask whether a repair is possible.
1. Tell people (console, Incidents). Stop everything that writes: `docker compose stop api worker slow-worker ai-worker beat pgbouncer`.
2. Note the moment in UTC, just before the mistake.
3. `docker compose stop postgres backup`, and copy the volume `postgres` away. Do not delete it.
4. Restore. The command refuses while PostgreSQL runs or when there is no backup, and then deletes the data folder:
   ```bash
   docker compose run --rm restore --to "2026-12-29 10:40:50+00"      # --repo 2 for the second place
   ```
5. `docker compose start postgres`. Wait until `SELECT pg_is_in_recovery()` answers `f`. Look at the newest records of one organisation.
6. **Erasures**: repeat each `tenant.erased` and `contact.erased` that happened after that moment. The list is in your own notes of leaving organisations, because the activity log went back too.
7. Sign everyone out ([how](security-operations.md#sign-everyone-out-suspected-session-store-compromise)), start the rest, make a full backup.
8. Documents that went to a tax authority after the moment exist there and not here. Compare the numbers before new invoices are issued.

## The machine is lost
1. Set up a new server with Ansible and the same inventory: [how](server.md). The same passwords, above all those for backups and encryption.
2. Install the last release: `ti-release` starts it with an empty database. Then stop everything: `docker compose stop`.
3. `docker compose run --rm restore --repo 2`, then start `postgres` and go on with steps 5 to 8 above. The first repository notices the change and starts again with a full backup.
