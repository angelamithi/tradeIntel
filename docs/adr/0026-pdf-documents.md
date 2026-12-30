# ADR-0026: PDF documents made on request

- Status: Accepted
- Date: 2026-12-29

## Decision
- ReportLab, as the specification asks, in one module (`sales/pdf.py`). PDFs are made for each request with the rights of the person who asks, and are not stored.
- Text from people is escaped, and the library may not fetch pictures or addresses. A test puts markup into every field.
- DejaVu Sans is embedded (free licence, in `app/assets`). It covers Latin, Greek, Cyrillic and Arabic letters. **Chinese characters, for example in the name of a supplier, are printed as boxes.**
- Sharing uses the share sheet of the phone or computer, so WhatsApp and mail get the file itself. No public link is ever created. Where files cannot be shared, only the download is offered.

## Consequences
- An invoice printed twice is the same, because it is made from what was stored. A quotation follows later changes of the seller's details.
- Making a PDF takes some computing time in the API. If that becomes a burden, it moves to the worker.
