# ADR-0034: Backups with pgBackRest, proved every week

- Status: Accepted
- Date: 2026-12-29

## Decision
- pgBackRest in the database image. Every change goes to the repository within five minutes at most, a backup every night, a full one on Sunday, kept for five weeks.
- Encrypted (AES-256) before it is written. The password is outside of the repository.
- After each backup all files are read and compared. pgBackRest reports damage but still ends with success, so the script reads its words.
- After the full backup it is restored into an empty folder, started, read completely and compared. Only that sets `restore_test`.
- Redis is not backed up: sessions end, and the queue is filled again from the outbox.

## Consequences
- Aim: at most 5 minutes of data lost. Time to restore depends on size and was measured only with a small database.
- The repository is on the same machine until a second one is set. **That is no protection against the loss of the machine.** A second repository needs a storage service, which costs money: the owner decides.
- Photos and files are in PostgreSQL, so they are in the backup.
