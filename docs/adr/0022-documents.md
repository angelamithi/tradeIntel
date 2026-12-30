# ADR-0022: Documents in PostgreSQL, closed until checked

- Status: Accepted by the implementer, follows the owner's choice in ADR-0013
- Date: 2026-12-28

## Decision
- PDF, JPEG, PNG and WebP up to 5 MB, 30 per record, counted against the same quota as photos. The type is taken from the content, not the name.
- **Pictures are drawn again**, as in ADR-0013, and can be opened at once.
- **A PDF stays closed until the worker has checked it.** ClamAV looks for known malware. A separate process without environment, with limits on memory, time, files and
  child processes, looks for scripts, embedded files, active forms and launch actions, also inside compressed objects. Encrypted and damaged files are refused.
- A blocked file is deleted at once; the name and reason stay. If the scanner does not answer clearly, the file stays closed and is tried again.
- Without a scanner, files are marked "Not scanned for viruses". Staging and production refuse PDF files until one is configured.
- PDFs are only ever downloaded, never shown inside the page, with a policy that forbids everything.
- Access follows the record: who may see the supplier, order, shipment, sample or product may see its files. Opening one is audited.

## Consequences
ClamAV needs about 1.5 GB of memory and internet access for signatures, so it is optional in development. It finds known malware only. Documents enlarge
the database like photos do; move them to object storage at the same point (50 GB).
