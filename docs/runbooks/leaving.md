# An organisation leaves

Reasons: [ADR-0032](../adr/0032-leaving-and-erasing.md).

1. An owner asks under Settings, Plan and use, "Take a copy or close". Or you close it in the console, with a reason.
2. Ask them whether they have their copy, and whether they know that tax law makes them keep books for years. Send the last charge.
3. A dispute, an open claim or an order of an authority: console, "Put erasing on hold".
4. When the day in the console has come and nothing is on hold, a person with access to the server runs:
   ```bash
   docker compose run --rm -it -e TI_MIGRATION_DATABASE_URL="postgresql+psycopg://ti_owner:...@postgres:5432/tradeintel" api python -m app.cli erase-tenant <short name>
   ```
   It asks for the short name again, does everything or nothing, and prints how many rows went.
5. Write the date and the ID of the organisation into your own list **outside of the system**. After a restore of an older backup the erasure has to be repeated.
6. The copies in backups are gone after `BACKUP_WEEKS`.

The alert list has none for this. `ti_erasures_due` in Grafana shows how many wait.
Pictures and files that a person downloaded, mails and papers are outside of all this.
