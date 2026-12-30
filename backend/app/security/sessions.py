"""Live session state in Redis (ADR-0004). Redis errors fail closed.

An access token is "<session id>.<secret>". Only the hash of the secret is stored, under the session id, so
one lookup authenticates a request and one delete revokes it. PostgreSQL holds the durable session record.
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from app.core import redis
from app.core.config import get_settings
from app.security import crypto

ClientType = Literal["web", "native"]


@dataclass(frozen=True)
class Principal:
    session_id: UUID
    user_id: UUID
    tenant_id: UUID | None
    mfa: bool
    client_type: ClientType
    csrf: str


def _key(session_id: UUID) -> str:
    return f"session:{session_id}"


def issue(session_id: UUID, user_id: UUID, tenant_id: UUID | None, mfa: bool, client_type: ClientType) -> str:
    """Create a new access token. Any earlier access token of the session stops working."""
    secret = crypto.new_token()
    state = {
        "u": str(user_id),
        "t": str(tenant_id) if tenant_id else None,
        "m": mfa,
        "c": client_type,
        "x": crypto.new_token(),
        "h": crypto.sha256(secret),
    }
    with redis.fail_closed():
        redis.state().set(_key(session_id), json.dumps(state), ex=get_settings().access_token_ttl_seconds)
    return f"{session_id}.{secret}"


def authenticate(token: str) -> Principal | None:
    sid, _, secret = token.partition(".")
    try:
        session_id = UUID(sid)
    except ValueError:
        return None
    with redis.fail_closed():
        raw = redis.state().get(_key(session_id))
    if not isinstance(raw, str):
        return None
    s = json.loads(raw)
    if not crypto.equal(s["h"], crypto.sha256(secret)):
        return None
    return Principal(session_id, UUID(s["u"]), UUID(s["t"]) if s["t"] else None, s["m"], s["c"], s["x"])


def drop(session_ids: Iterable[UUID]) -> None:
    keys = [_key(s) for s in session_ids]
    if keys:
        with redis.fail_closed():
            redis.state().delete(*keys)
