"""Operator commands. They need TI_MIGRATION_DATABASE_URL, which the API and workers do not receive.

python -m app.cli create-platform-admin <email> <full name>
python -m app.cli reset-mfa <email>
python -m app.cli reencrypt-secrets
python -m app.cli erase-tenant <short name>
python -m app.cli seed
"""

import argparse
import getpass
import os
import sys
from uuid import UUID, uuid4

import pyotp
from pydantic import TypeAdapter
from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.orm import Session

from app import models  # noqa: F401
from app.core.config import get_settings
from app.core.db import uow
from app.domains.audit import service as audit
from app.domains.connections.models import PaymentConnection
from app.domains.identity.models import MfaRecoveryCode, User, UserMfa
from app.domains.identity.schemas import Email, NewPassword
from app.domains.identity.service import revoke_sessions
from app.domains.leaving.erase import NotAllowed, erase
from app.domains.tenancy.models import Tenant
from app.security import crypto


def grant_platform_admin(email: str, full_name: str, password: str, totp_secret: str | None = None) -> UUID:
    email = TypeAdapter(Email).validate_python(email)
    TypeAdapter(NewPassword).validate_python(password)
    with uow("auth") as db:
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if user is None:
            user = User(
                id=uuid4(),
                email=email,
                full_name=full_name,
                password_hash=crypto.hash_password(password),
                email_verified_at=func.now(),
            )
            db.add(user)
            db.flush()
            if totp_secret:
                add_mfa(user.id, totp_secret, db)
        audit.record_identity(db, user.id, "platform_admin.granted")
        user_id = user.id
    # No runtime role may write this table, so only someone with the migration role can create an admin.
    engine = create_engine(os.environ["TI_MIGRATION_DATABASE_URL"])
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO platform_admins (user_id) VALUES (:u) ON CONFLICT DO NOTHING"), {"u": user_id}
        )
    engine.dispose()
    return user_id


def add_mfa(user_id: UUID, secret: str, db: Session) -> None:
    pyotp.TOTP(secret).now()  # Fails early on a malformed secret.
    db.add(UserMfa(user_id=user_id, secret_encrypted=crypto.encrypt(secret), confirmed_at=func.now()))
    db.get_one(User, user_id).mfa_enabled = True


def reencrypt_secrets() -> int:
    """Encrypt every stored secret with the first key in TI_ENCRYPTION_KEYS. Then older keys can go."""
    with uow("auth") as db:
        rows = list(db.execute(select(UserMfa).with_for_update()).scalars())
        for row in rows:
            row.secret_encrypted = crypto.encrypt(crypto.decrypt(row.secret_encrypted))
        count = len(rows)
    # Secrets of payment connections belong to organisations, so each is visible only inside its own.
    with uow("platform") as db:
        tenants = list(db.execute(select(Tenant.id)).scalars())
    for tenant_id in tenants:
        with uow("app", tenant_id=tenant_id) as db:
            for connection in db.execute(select(PaymentConnection).with_for_update()).scalars():
                connection.secret = crypto.encrypt(crypto.decrypt(connection.secret))
                count += 1
    with uow("auth") as db:
        audit.record_identity(db, None, "secrets.reencrypted", changes={"count": count})
    return count


def erase_tenant(slug: str) -> dict[str, int]:
    engine = create_engine(os.environ["TI_MIGRATION_DATABASE_URL"], hide_parameters=True)
    try:
        with engine.begin() as conn:
            done = erase(conn, slug)
    finally:
        engine.dispose()
    with uow("platform") as db:
        audit.record_platform(
            db, None, "tenant.erased", target=("tenant", slug), changes={"records": sum(done.values())}
        )
    return done


def reset_mfa(email: str) -> None:
    """For someone who lost both phone and recovery codes. Verify who they are by other means first.

    This is not a tenant function: an account can belong to several tenants, and an administrator of one must
    not weaken it for the others.
    """
    email = TypeAdapter(Email).validate_python(email)
    with uow("auth") as db:
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if user is None:
            sys.exit("No such account")
        user.mfa_enabled = False
        db.execute(delete(UserMfa).where(UserMfa.user_id == user.id))
        db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
        revoke_sessions(db, user.id, reason="mfa_reset_by_operator")
        audit.record_identity(db, user.id, "mfa.reset_by_operator")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-platform-admin", help="Create a platform administrator")
    admin.add_argument("email")
    admin.add_argument("full_name")
    commands.add_parser("seed", help="Create fictional tenants and users (never in production)")
    commands.add_parser("reencrypt-secrets", help="Move stored secrets to the newest encryption key")
    lost = commands.add_parser("reset-mfa", help="Turn off MFA for one person whose identity you verified")
    lost.add_argument("email")
    gone = commands.add_parser("erase-tenant", help="Erase the records of a closed organisation for good")
    gone.add_argument("slug")
    args = parser.parse_args()
    if args.command == "erase-tenant":
        if input(f"Type {args.slug} again to erase all its records for good: ") != args.slug:
            sys.exit("Nothing was erased")
        try:
            for table, count in erase_tenant(args.slug).items():
                print(f"{table}: {count}")
        except NotAllowed as exc:
            sys.exit(f"Nothing was erased. {exc}")
        return
    if args.command == "reencrypt-secrets":
        print(f"Re-encrypted {reencrypt_secrets()} secrets")
        return
    if args.command == "reset-mfa":
        reset_mfa(args.email)
        print("Done. They must turn it on again before using sensitive functions.")
        return
    if args.command == "seed":
        if get_settings().env == "production":
            sys.exit("Fictional organisations are never created in production")
        from app.seed import seed

        seed()
    else:
        password = getpass.getpass("Password (at least 12 characters): ")
        if password != getpass.getpass("Repeat: "):
            sys.exit("The passwords do not match")
        grant_platform_admin(args.email, args.full_name, password)
        print("Created. Sign in and turn on multi-factor authentication before using the platform console.")


if __name__ == "__main__":
    main()
