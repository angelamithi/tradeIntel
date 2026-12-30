"""Signed-in sessions for load tests, without the slow password check of each. Refuses production.

docker compose exec -T api python - 1000 < tests/load/sessions.py > sessions.json
The load test then measures requests, not signing in, which is limited on purpose.
"""

import json
import sys
from uuid import uuid4

from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import uow
from app.security import sessions

if get_settings().env == "production":
    sys.exit("Not in production")
ROLES = ("tenant_owner", "accountant", "research_supervisor", "sales_representative", "field_marketer")
out = []
with uow("platform") as db:
    rows = db.execute(text("SELECT id FROM tenants WHERE slug LIKE 'load-%' ORDER BY random() LIMIT :n"), {"n": int(sys.argv[1])})
    tenants = list(rows.scalars())
for n, tenant in enumerate(tenants):
    with uow("app", tenant_id=tenant) as db:
        role = ROLES[n % 5] if n % 10 < 5 else "field_marketer"  # Six of ten are in the field
        user = db.execute(
            text(
                "SELECT m.user_id FROM memberships m JOIN membership_roles r ON r.membership_id = m.id "
                "JOIN roles o ON o.id = r.role_id WHERE o.system_key = :r ORDER BY random() LIMIT 1"
            ),
            {"r": role},
        ).scalar_one()
        category = db.execute(text("SELECT id FROM categories LIMIT 1")).scalar_one()
        name = db.execute(text("SELECT name FROM tenants WHERE id = :t"), {"t": tenant}).scalar_one()
    token = sessions.issue(uuid4(), user, tenant, True, "native")
    out.append({"token": token, "role": role, "tenant": str(tenant), "user": str(user), "name": name, "category": str(category)})
json.dump(out, sys.stdout)
