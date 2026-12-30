"""Builders and an API client for integration tests. They go through real services and roles."""

import email
import re
import time
from dataclasses import dataclass, field
from email import policy
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pyotp
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select

from app.cli import add_mfa, grant_platform_admin
from app.core.config import get_settings
from app.core.db import uow
from app.domains.access.models import Invitation, Membership, MembershipRole, Role
from app.domains.identity.models import User, UserMfa
from app.domains.platform.schemas import TenantCreate
from app.domains.platform.service import provision_tenant
from app.domains.tenancy.service import refresh_seat_usage
from app.main import app
from app.security import crypto

PASSWORD = "Mvua-nyingi-2026"
TOTP = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
ORIGIN = "http://testserver"


def unique(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


class Api:
    """A browser-like client: cookies, Origin and CSRF header."""

    def __init__(self) -> None:
        self.http = TestClient(app, base_url=ORIGIN, raise_server_exceptions=False)
        self.csrf = ""

    def request(self, method: str, path: str, **kw: Any) -> Any:
        headers = {"Origin": ORIGIN, "X-CSRF-Token": self.csrf, **kw.pop("headers", {})}
        return self.http.request(method, f"/api/v1{path}", headers=headers, **kw)

    def get(self, path: str, **kw: Any) -> Any:
        return self.request("GET", path, **kw)

    def post(self, path: str, json: Any = None, **kw: Any) -> Any:
        return self.request("POST", path, json={} if json is None else json, **kw)

    def put(self, path: str, json: Any, **kw: Any) -> Any:
        return self.request("PUT", path, json=json, **kw)

    def patch(self, path: str, json: Any, **kw: Any) -> Any:
        return self.request("PATCH", path, json=json, **kw)

    def me(self) -> Any:
        body = self.get("/auth/me").json()
        self.csrf = body["csrf_token"]
        return body

    def login(self, address: str, password: str = PASSWORD) -> "Api":
        r = self.post("/auth/login", {"email": address, "password": password})
        assert r.status_code == 200, r.text
        if r.json()["status"] == "mfa_required":
            forget_totp(address)
            r = self.post("/auth/mfa/verify", {"mfa_token": r.json()["mfa_token"], "code": code()})
            assert r.status_code == 200, r.text
        self.me()
        return self


def code(offset: int = 0) -> str:
    return pyotp.TOTP(TOTP).at(int(time.time()) + offset * 30)


def forget_totp(address: str) -> None:
    """Tests sign in several times within 30 seconds; replay protection has its own test."""
    with uow("auth") as db:
        user = db.execute(select(User).where(User.email == address)).scalar_one()
        db.get_one(UserMfa, user.id).last_used_step = None


def make_user(address: str, *, mfa: bool = False) -> UUID:
    with uow("auth") as db:
        user = User(
            id=uuid4(), email=address, full_name="Test Person", password_hash=crypto.hash_password(PASSWORD)
        )
        db.add(user)
        db.flush()
        if mfa:
            add_mfa(user.id, TOTP, db)
        return user.id


_admin: UUID | None = None


def platform_admin() -> tuple[str, UUID]:
    global _admin
    address = "admin@platform-test.example"
    if _admin is None:
        with uow("auth") as db:
            found = db.execute(select(User.id).where(User.email == address)).scalar_one_or_none()
        _admin = found or grant_platform_admin(address, "Admin", PASSWORD, TOTP)
    return address, _admin


@dataclass
class World:
    """One tenant with an owner. Add people with `member`."""

    tenant_id: UUID
    slug: str
    owner_email: str
    owner_id: UUID
    roles: dict[str, UUID] = field(default_factory=dict)

    def member(
        self, role: str | UUID, *, branch: UUID | None = None, address: str | None = None, mfa: bool = True
    ) -> str:
        address = address or f"{unique('u')}@{self.slug}.example"
        with uow("auth") as db:
            user_id = db.execute(select(User.id).where(User.email == address)).scalar_one_or_none()
        user_id = user_id or make_user(address, mfa=mfa)
        role_id = self.roles.get(str(role), role)
        with uow("auth", tenant_id=self.tenant_id) as db:
            m = Membership(id=uuid4(), tenant_id=self.tenant_id, user_id=user_id, status="active")
            db.add(m)
            db.flush()
            db.add(
                MembershipRole(
                    tenant_id=self.tenant_id,
                    membership_id=m.id,
                    role_id=role_id,
                    scope_type="branch" if branch else "tenant",
                    branch_id=branch,
                )
            )
            refresh_seat_usage(db, self.tenant_id)
        return address

    def membership_id(self, address: str) -> UUID:
        with uow("app", tenant_id=self.tenant_id) as db:
            return db.execute(
                select(Membership.id).join(User, User.id == Membership.user_id).where(User.email == address)
            ).scalar_one()

    def api(self, address: str | None = None) -> Api:
        return Api().login(address or self.owner_email)

    def owner(self) -> Api:
        return self.api()


def make_world(*, seats: int = 50, status: str | None = None) -> World:
    slug = unique("t")
    owner = f"owner@{slug}.example"
    _, admin_id = platform_admin()
    with uow("platform", user_id=admin_id) as db:
        body = TenantCreate(
            name=f"Tenant {slug}", slug=slug, owner_email=owner, seat_limit=seats, trial_days=0
        )
        tenant_id = provision_tenant(db, admin_id, body)
    world = World(tenant_id, slug, owner, uuid4())
    with uow("app", tenant_id=tenant_id) as db:
        world.roles = {str(r.system_key): r.id for r in db.execute(select(Role)).scalars()}
        db.execute(select(Invitation)).scalar_one().status = "revoked"
    world.member("tenant_owner", address=owner)
    with uow("auth") as db:
        world.owner_id = db.execute(select(User.id).where(User.email == owner)).scalar_one()
    return world


def owner_engine() -> Any:
    import os

    return create_engine(os.environ["TI_MIGRATION_DATABASE_URL"])


def mails(to: str | None = None) -> list[str]:
    """Bodies of messages written by the sandbox mail adapter, oldest first."""
    out = []
    for path in sorted(Path(get_settings().mail_file_dir).glob("*.eml")):
        msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
        if to is None or msg["To"] == to:
            out.append(msg.get_content())
    return out


def link_token(body: str) -> str:
    match = re.search(r"#token=(\S+)", body)
    assert match
    return match.group(1)
