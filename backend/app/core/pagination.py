"""Stable keyset pagination on (created_at, id), newest first."""

import base64
import binascii
import json
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel
from sqlalchemy import Select, tuple_
from sqlalchemy.orm import Session

from app.core.errors import Unprocessable


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


class PageParams(BaseModel):
    limit: int
    cursor: str | None


def page_params(
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=300)] = None,
) -> PageParams:
    return PageParams(limit=limit, cursor=cursor)


def encode(created_at: datetime, id_: UUID) -> str:
    return base64.urlsafe_b64encode(json.dumps([created_at.isoformat(), str(id_)]).encode()).decode()


def decode(cursor: str) -> tuple[datetime, UUID]:
    try:
        created, id_ = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return datetime.fromisoformat(created), UUID(id_)
    except (ValueError, TypeError, AttributeError, binascii.Error) as exc:
        raise Unprocessable("The page cursor is not valid", code="invalid_cursor") from exc


def fetch_page(
    db: Session, stmt: Select[Any], model: Any, params: PageParams
) -> tuple[list[Any], str | None]:
    """Rows of one page and the next cursor, for a select whose first column is `model`."""
    if params.cursor:
        stmt = stmt.where(tuple_(model.created_at, model.id) < decode(params.cursor))
    rows = db.execute(stmt.order_by(model.created_at.desc(), model.id.desc()).limit(params.limit + 1)).all()
    page = list(rows[: params.limit])
    more = len(rows) > params.limit
    return page, encode(page[-1][0].created_at, page[-1][0].id) if more else None


def paginate[T](
    db: Session, stmt: Select[Any], model: Any, params: PageParams, convert: Callable[[Any], T]
) -> Page[T]:
    """Like fetch_page, with `convert` applied to each whole row."""
    rows, cursor = fetch_page(db, stmt, model, params)
    return Page(items=[convert(r) for r in rows], next_cursor=cursor)
