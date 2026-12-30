"""Imports every model so that metadata is complete for Alembic."""

from app.ai import models as ai
from app.core.db import Base
from app.core.idempotency import IdempotencyRecord
from app.core.outbox import OutboxEvent
from app.domains.access import models as access
from app.domains.accounting import models as accounting
from app.domains.audit import models as audit
from app.domains.catalogue import models as catalogue
from app.domains.connections import models as connections
from app.domains.customers import models as customers
from app.domains.documents import models as documents
from app.domains.identity import models as identity
from app.domains.imports import models as imports
from app.domains.inventory import models as inventory
from app.domains.leaving import models as leaving
from app.domains.opportunities import models as opportunities
from app.domains.platform import models as platform
from app.domains.privacy import models as privacy
from app.domains.purchasing import models as purchasing
from app.domains.quality import models as quality
from app.domains.research import models as research
from app.domains.sales import models as sales
from app.domains.sourcing import models as sourcing
from app.domains.tenancy import models as tenancy

__all__ = [
    "Base",
    "IdempotencyRecord",
    "OutboxEvent",
    "access",
    "accounting",
    "ai",
    "audit",
    "catalogue",
    "connections",
    "customers",
    "documents",
    "identity",
    "imports",
    "inventory",
    "leaving",
    "opportunities",
    "platform",
    "privacy",
    "purchasing",
    "quality",
    "research",
    "sales",
    "sourcing",
    "tenancy",
]
