# ADR-0031: Support looks only with leave, and never touches

- Status: Accepted
- Date: 2026-12-29

## Context
The specification asks for no browsing of tenant data by default, and for exceptional access with approval, expiry, reason and trail.

## Decision
- A platform administrator asks for named areas and 1 to 72 hours. An owner or administrator of the organisation allows it, for all or fewer areas, or refuses. The hours count from then.
- **The database refuses** that the platform approves, extends or widens its own request (migration 0019). A person who belongs to both sides cannot decide about their own request.
- Reading only: every method but GET is refused, whatever the area allows. Files, photos, PDFs, exports, the assistant and the activity log stay closed. Telephone numbers, exact places and names of who signed for goods are left out.
- Each page that is opened is written into the activity log of the organisation. Ending works on the next request.
- A second factor is needed.

## Consequences
- Support cannot repair anything inside an organisation. It explains, and the organisation acts.
- Names of customers, notes and reasons can still hold personal data. That is why areas are chosen one by one.
- There is no access in an emergency without leave. Work on the database itself is outside of this and needs its own agreement.
