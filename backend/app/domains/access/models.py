from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamps, UuidPk

TZ = DateTime(timezone=True)


class Permission(Base):
    __tablename__ = "permissions"

    code: Mapped[str] = mapped_column(primary_key=True)
    description: Mapped[str]
    privileged: Mapped[bool]
    branch_scopable: Mapped[bool]


class SystemRolePermission(Base):
    """Permissions of default roles. Global, so a migration can extend a default role for every tenant."""

    __tablename__ = "system_role_permissions"

    system_key: Mapped[str] = mapped_column(primary_key=True)
    permission_code: Mapped[str] = mapped_column(ForeignKey("permissions.code"), primary_key=True)


class Role(UuidPk, Timestamps, Base):
    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        Index("uq_roles_tenant_id_lower_name", "tenant_id", text("lower(name)"), unique=True),
        UniqueConstraint("tenant_id", "system_key"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str]
    description: Mapped[str] = mapped_column(server_default="", default="")
    system_key: Mapped[str | None]
    version: Mapped[int] = mapped_column(server_default="1", default=1)


class RolePermission(Base):
    __tablename__ = "role_permissions"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "role_id"], ["roles.tenant_id", "roles.id"], ondelete="CASCADE"),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    role_id: Mapped[UUID] = mapped_column(primary_key=True)
    permission_code: Mapped[str] = mapped_column(ForeignKey("permissions.code"), primary_key=True)


class Membership(UuidPk, Timestamps, Base):
    __tablename__ = "memberships"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'suspended', 'removed')", name="status"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "user_id"),
        Index("ix_memberships_user_id", "user_id"),
        Index("ix_memberships_page", "tenant_id", "created_at", "id"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str]


_SCOPE_SHAPE = (
    "(scope_type = 'tenant' AND branch_id IS NULL) OR (scope_type = 'branch' AND branch_id IS NOT NULL)"
)


class MembershipRole(UuidPk, Base):
    __tablename__ = "membership_roles"
    __table_args__ = (
        CheckConstraint(_SCOPE_SHAPE, name="scope_shape"),
        ForeignKeyConstraint(
            ["tenant_id", "membership_id"], ["memberships.tenant_id", "memberships.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(["tenant_id", "role_id"], ["roles.tenant_id", "roles.id"]),
        ForeignKeyConstraint(["tenant_id", "branch_id"], ["branches.tenant_id", "branches.id"]),
        UniqueConstraint(
            "tenant_id", "membership_id", "role_id", "branch_id", postgresql_nulls_not_distinct=True
        ),
        Index("ix_membership_roles_tenant_id_role_id", "tenant_id", "role_id"),
    )

    tenant_id: Mapped[UUID]
    membership_id: Mapped[UUID]
    role_id: Mapped[UUID]
    scope_type: Mapped[str]
    branch_id: Mapped[UUID | None]


class Invitation(UuidPk, Timestamps, Base):
    __tablename__ = "invitations"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'accepted', 'revoked')", name="status"),
        Index("ix_invitations_page", "tenant_id", "created_at", "id"),
        CheckConstraint("email = lower(btrim(email))", name="email_normalised"),
        UniqueConstraint("tenant_id", "id"),
        Index(
            "uq_invitations_tenant_id_email_pending",
            "tenant_id",
            "email",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    email: Mapped[str]
    status: Mapped[str]
    # Null until the worker creates the link. The raw token exists only in the email (ADR-0008), or with `by_hand`
    # only on the screen of whoever added the person, who passes it on as a temporary password (ADR-0037).
    by_hand: Mapped[bool] = mapped_column(server_default="false", default=False)
    token_hash: Mapped[str | None] = mapped_column(unique=True)
    sent_at: Mapped[datetime | None] = mapped_column(TZ)
    expires_at: Mapped[datetime] = mapped_column(TZ)
    invited_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    accepted_at: Mapped[datetime | None] = mapped_column(TZ)


class InvitationRole(UuidPk, Base):
    __tablename__ = "invitation_roles"
    __table_args__ = (
        CheckConstraint(_SCOPE_SHAPE, name="scope_shape"),
        ForeignKeyConstraint(
            ["tenant_id", "invitation_id"], ["invitations.tenant_id", "invitations.id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(["tenant_id", "role_id"], ["roles.tenant_id", "roles.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "branch_id"], ["branches.tenant_id", "branches.id"]),
        UniqueConstraint(
            "tenant_id", "invitation_id", "role_id", "branch_id", postgresql_nulls_not_distinct=True
        ),
    )

    tenant_id: Mapped[UUID]
    invitation_id: Mapped[UUID]
    role_id: Mapped[UUID]
    scope_type: Mapped[str]
    branch_id: Mapped[UUID | None]
