# Releases

`make test-release` tries all of this for real on one machine with Docker: first installation, a release that changes the database, one that does not start, going back, and what is refused.

## Release
1. Merge to `main`. CI is green.
2. Actions, "Release images", Run. It builds, scans, signs, and leaves `release.txt`.
3. Actions, "Deploy", with the number of that run (it is in the address). It installs on staging, opens pages as people of two organisations, attacks staging with ZAP and measures the speed.
4. People try what changed on staging, with [the acceptance tests](../acceptance-tests.md) for larger changes.
5. The same again with "production" ticked. GitHub waits until somebody approves.
6. Look at Health in the console, 10 minutes later at the alerts.

Tell people before a release during working hours: about 20 seconds without service.

## It went wrong
It goes back by itself when the new release does not start or does not answer. Then the action is red, and `/var/lib/tradeintel/failed-<release>.log` on the server says why.

A mistake that shows only later: `sudo ti-release rollback` on the server, or with the deployment key `ssh deploy@server rollback`. **New records stay.** If the change of the database itself did damage, going back does not
repair it: [go back to a moment](backup-and-restore.md#go-back-to-a-moment), which loses what came after.

`sudo ti-release status` shows what runs, what ran before, and the last events.

## Migrations
Old program and new structure have to work together for one release:
- Add columns with a default or as nullable, add tables. Never rename, never drop, never make stricter in the same release.
- Fill large tables in steps, by a job and not in the migration.
- Remove what is no longer used one release later.
