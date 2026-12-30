# ADR-0013: Photos in PostgreSQL

- Status: Accepted by the owner on 2026-12-28. Replaces the S3-compatible object storage of section 3 of the specification for survey photos
- Date: 2026-12-28

## Context
The specification asks for private object storage with signed URLs. The owner decided to keep photos in PostgreSQL.

## Decision
Metadata is in `attachments`, bytes are in `attachment_blobs`, both under forced RLS. The API reads the bytes after checking the survey's visibility on every request, so there are no signed URLs. Photos are shrunk on the device, then decoded and re-encoded on the server to at most 1600 px plus a thumbnail. A survey holds at most 6 photos, a row at most 2 MB, and a tenant at most its plan's quota (2 GB by default).

## Consequences
One system to secure and back up, isolation by the same RLS as everything else, and survey and photo deleted together. The price: a photo of 300 KB makes the database, its backups and its replication stream larger by as much. 100,000 photos are roughly 30 GB. Reading a photo occupies an API slot and a database connection. **Review this decision when photos pass 50 GB or backups no longer meet the recovery time.** The bytes are read and written only by three functions in `research/service.py`, so moving them later is contained.

## Alternatives considered
S3-compatible storage: cheaper at scale and lighter backups, but a second system with its own access control.
