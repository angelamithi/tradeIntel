"""Permission catalogue and default roles.

This module is the source for the seed data in migrations. A test compares it with the database. Only
permissions that an endpoint enforces belong here; later phases add their own together with a migration.
"""

from collections.abc import Iterable
from typing import NamedTuple

# Bump whenever the catalogue changes, so cached permission sets built from the old one are ignored.
CATALOG_VERSION = 8


class Perm(NamedTuple):
    code: str
    description: str
    privileged: bool = False  # Holding it requires an MFA-verified session.
    branch_scopable: bool = False  # May be limited to one branch.


PERMISSIONS: tuple[Perm, ...] = (
    Perm("tenant:read_own", "View organisation profile"),
    Perm("tenant:update", "Edit organisation profile", privileged=True),
    Perm("subscription:read_own", "View plan and seat usage"),
    Perm("branch:read_all", "View branches", branch_scopable=True),
    Perm("branch:create", "Create branches"),
    Perm("branch:update", "Edit and archive branches", branch_scopable=True),
    Perm("membership:read_all", "View members and their roles"),
    Perm("membership:manage", "Suspend, reactivate and remove members", privileged=True),
    Perm("invitation:read_all", "View invitations"),
    Perm("invitation:create", "Invite people", privileged=True),
    Perm("invitation:void", "Revoke invitations", privileged=True),
    Perm("role:read_all", "View roles and permissions"),
    Perm("role:manage", "Create, edit and delete custom roles", privileged=True),
    Perm("role:assign", "Change which roles a member has", privileged=True),
    Perm("audit:read_all", "View the audit trail"),
    Perm("audit:export", "Export the audit trail", privileged=True),
    # Phase 2
    Perm("catalogue:read_all", "View products and categories"),
    Perm("catalogue:manage", "Edit products, categories and exchange rates"),
    Perm("customer:read_own", "View assigned customers and those they added"),
    Perm("customer:read_all", "View all customers", branch_scopable=True),
    Perm("customer:create", "Add customers"),
    Perm("customer:update", "Edit customers they can view"),
    Perm("assignment:read_all", "View who looks after which customers"),
    Perm("assignment:manage", "Assign customers and areas to marketers"),
    Perm("survey:create", "Record market surveys"),
    Perm("survey:read_own", "View their own surveys"),
    Perm("survey:read_all", "View all surveys and prices", branch_scopable=True),
    Perm("survey:approve", "Approve or reject surveys of others", branch_scopable=True),
    Perm("privacy:manage", "Set retention periods and erase contact details", privileged=True),
    # Phase 3
    Perm("supplier:read_cost", "View suppliers, their quotes and costs"),
    Perm("supplier:manage", "Add suppliers and quotes"),
    Perm("opportunity:read_all", "View product opportunities with costs and margins"),
    Perm("opportunity:manage", "Change weights, assumptions and ratings"),
    Perm("opportunity:export", "Export the ranking"),
    Perm("ai:use", "Ask the assistant. It sees only what the person may see"),
    Perm("ai:manage", "Turn the assistant on and limit its use", privileged=True),
    # Phase 4
    Perm("requisition:create", "Request goods to be bought"),
    Perm("requisition:approve", "Approve or reject requests of others"),
    Perm("purchase:read_cost", "View purchase orders, prices, payments and landed costs"),
    Perm("purchase:manage", "Prepare and change purchase orders"),
    Perm("purchase:approve", "Approve purchase orders prepared by others", privileged=True),
    Perm("purchase:receive", "Record received goods. Shows quantities, not prices"),
    Perm("purchase:over_receive", "Accept more goods than were ordered"),
    Perm("payment:record", "Record payments to suppliers"),
    Perm("shipment:read_all", "View shipments without costs"),
    Perm("shipment:manage", "Plan shipments and record milestones and costs"),
    Perm("landed_cost:approve", "Approve landed costs submitted by others"),
    Perm("customs:manage", "Enter duty, levy and tax rates"),
    Perm("quality:record", "Record samples and quality checks"),
    # Phase 5
    Perm("warehouse:manage", "Set up warehouses, bins and reorder levels"),
    Perm("stock:read_all", "View stock and its movements", branch_scopable=True),
    Perm("stock:move", "Move goods between bins, and send and receive transfers", branch_scopable=True),
    Perm("stock:reserve", "Reserve stock", branch_scopable=True),
    Perm("stock:adjust", "Count stock and report damage, losses and finds", branch_scopable=True),
    Perm("stock:approve", "Approve counts, adjustments and losses of others", branch_scopable=True),
    # Phase 6
    Perm("sale:read", "View quotations, orders, invoices and accounts of customers they can view"),
    Perm("sale:create", "Prepare quotations and orders"),
    Perm("sale:approve", "Approve special prices, and orders beyond the credit limit", privileged=True),
    Perm("price:manage", "Set selling prices"),
    Perm("credit:manage", "Set payment terms and credit limits of customers"),
    Perm("tax:manage", "Enter seller details, document numbers and sales tax rates", privileged=True),
    Perm("delivery:manage", "Pick, pack and dispatch goods and take them back", branch_scopable=True),
    Perm("invoice:issue", "Issue invoices and request credit notes"),
    Perm("credit_note:approve", "Approve credit notes requested by others", privileged=True),
    Perm("receivable:record", "Record and reverse payments of customers"),
    # Phase 7
    Perm("accounting:read", "View accounts, journal, reports, expenses and what is owed"),
    Perm("accounting:manage", "Start the books and change accounts", privileged=True),
    Perm("journal:create", "Propose journal entries"),
    Perm("journal:approve", "Approve journal entries of others", privileged=True),
    Perm("period:close", "Close months and open them again", privileged=True),
    Perm("expense:create", "Enter expenses and view their own"),
    Perm("expense:approve", "Approve expenses and refunds entered by others", privileged=True),
    Perm("bank:reconcile", "Import bank statements and compare them with the books"),
    Perm("report:export", "Export the journal", privileged=True),
    Perm("connection:manage", "Connect a tax authority and payment providers", privileged=True),
    # Phase 8
    Perm("support:approve", "Let TradeIntel support look at chosen parts for some hours", privileged=True),
    Perm("tenant:export", "Take a copy of all records of the organisation", privileged=True),
    Perm("tenant:close", "Ask for the organisation to be closed and erased", privileged=True),
)

# Parts that a plan can leave out. Without a part, nobody in the organisation holds its permissions.
MODULES: dict[str, tuple[str, ...]] = {
    "assistant": ("ai:",),
    "connections": ("connection:",),
    "finance": ("accounting:", "journal:", "period:", "expense:", "bank:", "report:"),
    "sales": ("sale:", "price:", "credit:", "delivery:", "invoice:", "credit_note:", "receivable:"),
}


def codes_of(modules: Iterable[str]) -> frozenset[str]:
    prefixes = tuple(p for m in modules for p in MODULES.get(m, ()))
    return frozenset(p.code for p in PERMISSIONS if prefixes and p.code.startswith(prefixes))


PRIVILEGED = frozenset(p.code for p in PERMISSIONS if p.privileged)
BRANCH_SCOPABLE = frozenset(p.code for p in PERMISSIONS if p.branch_scopable)
ALL_CODES = frozenset(p.code for p in PERMISSIONS)

OWNER = "tenant_owner"
_STAFF = ("tenant:read_own", "branch:read_all")
_CATALOGUE = ("catalogue:read_all", "catalogue:manage")
_MARKETER = (
    "catalogue:read_all",
    "customer:read_own",
    "customer:create",
    "customer:update",
    "survey:create",
    "survey:read_own",
)
_RESEARCH = ("customer:read_all", "survey:read_all")
_COSTS = ("supplier:read_cost", "opportunity:read_all")


class SystemRole(NamedTuple):
    key: str
    name: str
    description: str
    permissions: tuple[str, ...]


SYSTEM_ROLES: tuple[SystemRole, ...] = (
    SystemRole(OWNER, "Tenant owner", "Full control of the organisation", tuple(sorted(ALL_CODES))),
    SystemRole(
        "tenant_administrator",
        "Tenant administrator",
        "Manages people, roles, branches and settings",
        tuple(sorted(ALL_CODES - {"tenant:close"})),
    ),
    SystemRole(
        "field_marketer", "Field marketer", "Collects market research in the field", (*_STAFF, *_MARKETER)
    ),
    SystemRole(
        "research_supervisor",
        "Research supervisor",
        "Reviews research and manages marketers",
        (
            *_STAFF,
            *_CATALOGUE,
            *_MARKETER,
            *_RESEARCH,
            "membership:read_all",
            "assignment:read_all",
            "assignment:manage",
            "survey:approve",
            "ai:use",
        ),
    ),
    SystemRole(
        "procurement_officer",
        "Procurement officer",
        "Manages suppliers and purchasing",
        (
            *_STAFF,
            "stock:read_all",
            *_CATALOGUE,
            *_COSTS,
            "survey:read_all",
            "supplier:manage",
            "opportunity:manage",
            "opportunity:export",
            "ai:use",
            "requisition:create",
            "requisition:approve",
            "purchase:read_cost",
            "purchase:manage",
            "purchase:receive",
            "shipment:read_all",
            "shipment:manage",
            "customs:manage",
            "quality:record",
            "expense:create",
        ),
    ),
    SystemRole(
        "warehouse_manager",
        "Warehouse manager",
        "Runs warehouses and stock control",
        (
            *_STAFF,
            "warehouse:manage",
            "stock:read_all",
            "stock:move",
            "stock:reserve",
            "stock:adjust",
            "stock:approve",
            *_CATALOGUE,
            "requisition:create",
            "purchase:receive",
            "purchase:over_receive",
            "shipment:read_all",
            "quality:record",
            "delivery:manage",
            "expense:create",
        ),
    ),
    SystemRole(
        "warehouse_attendant",
        "Warehouse attendant",
        "Receives, picks and counts stock",
        (
            *_STAFF,
            "stock:read_all",
            "stock:move",
            "stock:adjust",
            "catalogue:read_all",
            "purchase:receive",
            "shipment:read_all",
            "delivery:manage",
        ),
    ),
    SystemRole(
        "sales_representative",
        "Sales representative",
        "Manages customers and orders",
        (
            *_STAFF,
            "stock:read_all",
            "stock:reserve",
            "catalogue:read_all",
            "customer:read_own",
            "customer:create",
            "customer:update",
            "requisition:create",
            "sale:read",
            "sale:create",
            "expense:create",
        ),
    ),
    SystemRole(
        "accountant",
        "Accountant",
        "Manages invoices, payments and the ledger",
        (
            *_STAFF,
            "stock:read_all",
            "subscription:read_own",
            "catalogue:read_all",
            "customer:read_all",
            *_COSTS,
            "ai:use",
            "purchase:read_cost",
            "payment:record",
            "shipment:read_all",
            "landed_cost:approve",
            "sale:read",
            "price:manage",
            "credit:manage",
            "tax:manage",
            "invoice:issue",
            "credit_note:approve",
            "receivable:record",
            "accounting:read",
            "accounting:manage",
            "journal:create",
            "journal:approve",
            "period:close",
            "expense:create",
            "expense:approve",
            "bank:reconcile",
            "report:export",
        ),
    ),
    SystemRole(
        "auditor",
        "Auditor",
        "Read-only access including the audit trail",
        (
            *_STAFF,
            "stock:read_all",
            "subscription:read_own",
            "membership:read_all",
            "invitation:read_all",
            "role:read_all",
            "audit:read_all",
            "audit:export",
            "catalogue:read_all",
            *_RESEARCH,
            *_COSTS,
            "assignment:read_all",
            "purchase:read_cost",
            "shipment:read_all",
            "sale:read",
            "accounting:read",
            "report:export",
        ),
    ),
)


# What an organisation can show to support. Never people's contact details, files, the trail or any setting.
SUPPORT_AREAS: dict[str, tuple[str, ...]] = {
    "people": ("membership:read_all", "role:read_all", "invitation:read_all"),
    "research": ("catalogue:read_all", "survey:read_all", "opportunity:read_all"),
    "purchasing": ("catalogue:read_all", "purchase:read_cost", "supplier:read_cost", "shipment:read_all"),
    "stock": ("catalogue:read_all", "stock:read_all"),
    "sales": ("catalogue:read_all", "customer:read_all", "sale:read"),
    "finance": ("accounting:read",),
}
