"""A copy of everything an organisation recorded, as one ZIP file.

Every table with a tenant is in it, unless it is named in `LEFT_OUT`. A test compares this with the database,
so a new table cannot be forgotten. All tables are read in one snapshot. The archive is written in
pieces, so its size does not matter for the memory of the worker.
"""

import csv
import hashlib
import io
import json
import zipfile
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import Table, func, insert, select, text, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import Base, get_sessionmaker, set_context, uow
from app.core.outbox import publish
from app.domains.audit import service as audit
from app.domains.audit.service import csv_safe
from app.domains.documents.models import Document, DocumentBlob
from app.domains.identity.models import User
from app.domains.leaving.models import ExportChunk, TenantExport
from app.domains.research.models import Attachment, AttachmentBlob
from app.domains.tenancy.models import Tenant

log = structlog.get_logger(__name__)
PIECE = 1024 * 1024

# Tables that are not in the copy, and why.
LEFT_OUT = {
    "attachment_blobs": "in the folder photos",
    "document_blobs": "in the folder documents",
    "export_chunks": "the copies themselves",
    "tenant_exports": "the copies themselves",
    "idempotency_records": "technical, kept for 7 days",
    "outbox_events": "technical",
}
SECRETS = {"token_hash", "secret"}  # Would let somebody in or sign payments

README = """TradeIntel: copy of the records of {name}
Made on {at} UTC.

data/       one file per table, one record per line, as JSON
tables/     the same as CSV for spreadsheets. Text that a spreadsheet could run as a formula starts with '
photos/     pictures from surveys, named by their ID in attachments
documents/  files, named by their ID in documents
manifest.json  number of records and SHA-256 of each file

IDs connect the tables: customer_id in one is id in customers. Times are UTC. Passwords and other secrets are
not included. The archive contains personal data and prices. Keep it like cash.
"""


class TooLarge(Exception):
    pass


class _Pieces(io.RawIOBase):
    """A file that can only be written to, and stores itself in pieces."""

    def __init__(self, tenant_id: UUID, export_id: UUID, limit: int) -> None:
        self.key = {"tenant_id": tenant_id, "export_id": export_id}
        self.limit, self.size, self.position = limit, 0, 0
        self.digest = hashlib.sha256()
        self.buffer = bytearray()

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        self.buffer += data
        self.size += len(data)
        if self.size > self.limit:
            raise TooLarge
        while len(self.buffer) >= PIECE:
            self._store(PIECE)
        return len(data)

    def _store(self, size: int) -> None:
        piece = bytes(self.buffer[:size])
        del self.buffer[:size]
        self.digest.update(piece)
        with uow("app", tenant_id=self.key["tenant_id"]) as db:
            db.execute(insert(ExportChunk).values(**self.key, position=self.position, content=piece))
        self.position += 1

    def finish(self) -> None:
        if self.buffer:
            self._store(len(self.buffer))


def exported_tables() -> list[Table]:
    return [t for t in Base.metadata.sorted_tables if "tenant_id" in t.c and t.name not in LEFT_OUT]


def _plain(value: object) -> object:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, Decimal | UUID | date):
        return str(value)
    return value


def _cell(value: object) -> str:
    if isinstance(value, dict | list):
        return csv_safe(json.dumps(value, ensure_ascii=False))
    # A negative amount is no formula, and it has to stay a number
    return str(value) if isinstance(value, Decimal | int | float) else csv_safe(_plain(value))


def _rows(db: Session, table: Table, tenant_id: UUID) -> Iterator[dict[str, Any]]:
    columns = [c for c in table.c if c.name not in SECRETS and c.name != "tenant_id"]
    stmt = select(*columns).where(table.c.tenant_id == tenant_id).order_by(*table.primary_key.columns)
    for row in db.execute(stmt.execution_options(yield_per=1000)):
        yield dict(row._mapping)


def _write_table(
    archive: zipfile.ZipFile, name: str, rows: Iterator[dict[str, Any]], manifest: dict[str, Any]
) -> int:
    count, digest = 0, hashlib.sha256()
    with archive.open(f"data/{name}.jsonl", "w") as out:
        for row in rows:
            line = (json.dumps({k: _plain(v) for k, v in row.items()}, ensure_ascii=False) + "\n").encode()
            digest.update(line)
            out.write(line)
            count += 1
    manifest[f"data/{name}.jsonl"] = {"records": count, "sha256": digest.hexdigest()}
    return count


def _write_csv(
    archive: zipfile.ZipFile, name: str, columns: list[str], rows: Iterator[dict[str, Any]]
) -> None:
    with (
        archive.open(f"tables/{name}.csv", "w") as raw,
        io.TextIOWrapper(raw, "utf-8-sig", newline="", write_through=True) as out,
    ):
        writer = csv.writer(out)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_cell(v) for v in row.values()])


def _people(db: Session) -> Iterator[dict[str, Any]]:
    for i, email, name in db.execute(select(User.id, User.email, User.full_name).order_by(User.id)):
        yield {"id": i, "email": email, "full_name": name}


def _files(db: Session, archive: zipfile.ZipFile, tenant_id: UUID) -> int:
    count = 0
    for folder, model, blob, key in (
        ("photos", Attachment, AttachmentBlob, AttachmentBlob.attachment_id),
        ("documents", Document, DocumentBlob, DocumentBlob.document_id),
    ):
        ids = list(
            db.execute(select(model.id).where(model.tenant_id == tenant_id).order_by(model.id)).scalars()
        )
        for id_ in ids:
            content = db.execute(
                select(blob.content).where(blob.tenant_id == tenant_id, key == id_)
            ).scalar_one_or_none()
            if content is None:
                continue
            raw = bytes(content)
            suffix = "pdf" if raw.startswith(b"%PDF") else "jpg"
            archive.writestr(zipfile.ZipInfo(f"{folder}/{id_}.{suffix}"), raw)
            count += 1
    return count


def _build(db: Session, row: TenantExport, target: _Pieces) -> tuple[int, int]:
    tenant = db.get_one(Tenant, row.tenant_id)
    manifest: dict[str, Any] = {}
    tables = exported_tables()
    total = 0
    now = datetime.now(UTC)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", README.format(name=tenant.name, at=f"{now:%Y-%m-%d %H:%M}"))
        profile = {c.name: getattr(tenant, c.name) for c in Tenant.__table__.columns}
        _write_table(archive, "tenant", iter([profile]), manifest)
        _write_table(archive, "members", _people(db), manifest)
        for table in tables:
            total += _write_table(archive, table.name, _rows(db, table, row.tenant_id), manifest)
            columns = [c.name for c in table.c if c.name not in SECRETS and c.name != "tenant_id"]
            _write_csv(archive, table.name, columns, _rows(db, table, row.tenant_id))
        if row.with_files:
            manifest["files"] = _files(db, archive, row.tenant_id)
        archive.writestr("manifest.json", json.dumps(manifest, indent=1))
    target.finish()
    return len(tables), total


def _set(tenant_id: UUID, export_id: UUID, status: str, expected: str, **values: Any) -> bool:
    with uow("app", tenant_id=tenant_id) as db:
        found = db.execute(
            update(TenantExport)
            .where(
                TenantExport.tenant_id == tenant_id, TenantExport.id == export_id,
                TenantExport.status == expected,
            )
            .values(status=status, **values)
            .returning(TenantExport.requested_by)
            .execution_options(synchronize_session=False)
        ).scalar_one_or_none()  # fmt: skip
        if found and status == "ready":
            publish(db, "export.ready", tenant_id, export_id=export_id)
        if found and status in ("ready", "failed"):
            audit.record(
                db, tenant_id, None, f"tenant_export.{status}", target=("tenant_export", export_id),
                changes={k: values[k] for k in ("rows", "byte_size", "problem") if k in values},
                actor_type="system",
            )  # fmt: skip
        return found is not None


def run(tenant_id: UUID, export_id: UUID) -> None:
    """In a worker of its own. Runs once: a second delivery of the same task finds it no longer queued."""
    if not _set(tenant_id, export_id, "running", "queued", started_at=func.now()):
        log.info("export_skipped")
        return
    settings = get_settings()
    target = _Pieces(tenant_id, export_id, settings.export_max_bytes)
    try:
        with get_sessionmaker("app")() as db:
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            set_context(db, tenant_id=tenant_id)
            db.execute(text("SELECT set_config('statement_timeout', '900s', true)"))
            row = db.get_one(TenantExport, export_id)
            tables, rows = _build(db, row, target)
            db.rollback()
    except Exception as exc:
        log.exception("export_failed")
        with uow("app", tenant_id=tenant_id) as db:
            db.execute(
                text("DELETE FROM export_chunks WHERE tenant_id = :t AND export_id = :e"),
                {"t": tenant_id, "e": export_id},
            )
        problem = "too_large" if isinstance(exc, TooLarge) else "error"
        _set(tenant_id, export_id, "failed", "running", problem=problem, finished_at=func.now())
        return
    _set(
        tenant_id, export_id, "ready", "running", tables=tables, rows=rows, byte_size=target.size,
        sha256=target.digest.hexdigest(), finished_at=func.now(),
        expires_at=datetime.now(UTC) + timedelta(days=settings.export_days),
    )  # fmt: skip


def pieces(tenant_id: UUID, export_id: UUID) -> Iterator[bytes]:
    """One short transaction for each piece, so that a slow download holds no connection."""
    position = 0
    while True:
        with uow("app", tenant_id=tenant_id) as db:
            piece = db.execute(
                select(ExportChunk.content).where(
                    ExportChunk.tenant_id == tenant_id, ExportChunk.export_id == export_id,
                    ExportChunk.position == position,
                )
            ).scalar_one_or_none()  # fmt: skip
        if piece is None:
            return
        yield bytes(piece)
        position += 1
