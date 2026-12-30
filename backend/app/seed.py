"""Fictional development data for two independent tenants.

Everything goes through the real services and runtime database roles, so seeding also exercises RLS. Both
tenants reuse the same branch codes, role names and one shared person on purpose, to make leaks visible.
Addresses use the reserved .example domain.
"""

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import service as ai
from app.ai.schemas import AiSettingsIn
from app.cli import add_mfa, grant_platform_admin
from app.core.db import uow
from app.domains.access import service as access
from app.domains.access.models import Invitation, Membership, Role
from app.domains.access.schemas import InvitationIn, RoleAssignment, RoleIn
from app.domains.accounting import bank, posting
from app.domains.accounting import service as accounting
from app.domains.accounting.models import Account
from app.domains.accounting.schemas import (
    DisbursementIn,
    ExpenseIn,
    JournalIn,
    JournalLineIn,
    StartIn,
    StatementIn,
)
from app.domains.catalogue import service as catalogue
from app.domains.catalogue.models import Variant
from app.domains.catalogue.schemas import PackIn, ProductIn, VariantIn
from app.domains.connections import fiscal, payments
from app.domains.connections.schemas import ConnectionIn, FiscalCodeIn, SimulateIn
from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.customers.schemas import CustomerAssignmentIn, CustomerBase
from app.domains.identity import service as identity
from app.domains.identity.models import User
from app.domains.identity.schemas import InvitationAcceptIn
from app.domains.imports import service as imports
from app.domains.imports.schemas import CostIn, EventIn, ShipmentIn, ShipmentItemIn, ShipmentItemsPut
from app.domains.inventory import service as inventory
from app.domains.inventory.models import Bin, Warehouse
from app.domains.inventory.schemas import (
    AdjustmentIn,
    AdjustmentItemIn,
    BinIn,
    ReservationIn,
    RuleIn,
    TransferIn,
    TransferLineIn,
    WarehouseIn,
)
from app.domains.opportunities import service as opportunities
from app.domains.opportunities.schemas import RatingIn, SetupIn
from app.domains.platform import billing as charges
from app.domains.platform import support
from app.domains.platform.models import Plan
from app.domains.platform.schemas import ChargeIn, PlanIn, SupportIn, TenantCreate
from app.domains.platform.service import provision_tenant
from app.domains.privacy import requests as privacy
from app.domains.purchasing import service as purchasing
from app.domains.purchasing.schemas import OrderIn, OrderItemIn, PaymentIn, ReceiptIn, ReceiptItemIn
from app.domains.research import service as research
from app.domains.research.schemas import ObservationIn, SurveySubmit
from app.domains.sales import billing, deliveries, orders, settings
from app.domains.sales.models import SalesOrder
from app.domains.sales.schemas import (
    CustomerPaymentIn,
    DeliveredIn,
    DeliveryIn,
    DispatchIn,
    InvoiceIn,
    LineIn,
    PriceIn,
    PriceListIn,
    QuotationIn,
    SalesOrderIn,
    SettingsIn,
    TaxRateIn,
    TermsIn,
)
from app.domains.sourcing import service as sourcing
from app.domains.sourcing.models import Supplier
from app.domains.sourcing.schemas import QuoteIn, SupplierIn
from app.domains.tenancy import service as tenancy
from app.domains.tenancy.models import Tenant
from app.domains.tenancy.schemas import BranchIn
from app.security import crypto
from app.security.authz import TenantContext, resolve
from app.security.sessions import Principal

PLATFORM_ADMIN = "platform.admin@tradeintel.example"
SHARED_USER = "grace.shared@consultants.example"


@dataclass(frozen=True)
class Person:
    email: str
    name: str
    role: str  # System key, or the name of a custom role.
    branch: str | None = None


@dataclass(frozen=True)
class SeedTenant:
    slug: str
    name: str
    owner: Person
    people: tuple[Person, ...]
    branches: tuple[tuple[str, str, str], ...]


def _people(domain: str) -> tuple[Person, ...]:
    roles = {
        "admin": ("Achieng Otieno", "tenant_administrator"),
        "marketer": ("Brian Kiptoo", "field_marketer"),
        "supervisor": ("Njeri Kamau", "research_supervisor"),
        "procurement": ("Hassan Abdi", "procurement_officer"),
        "warehouse": ("Mutua Musyoka", "warehouse_manager"),
        "attendant": ("Wanjiku Maina", "warehouse_attendant"),
        "sales": ("Kevin Odhiambo", "sales_representative"),
        "accounts": ("Fatuma Ali", "accountant"),
        "auditor": ("Peter Njoroge", "auditor"),
    }
    return tuple(Person(f"{key}@{domain}", name, role) for key, (name, role) in roles.items())


TENANTS = (
    SeedTenant(
        "savanna-supplies",
        "Savanna Supplies Ltd (fictional)",
        Person("owner@savanna.example", "Amina Wekesa", "tenant_owner"),
        (
            *_people("savanna.example"),
            Person("branch@savanna.example", "Daniel Cheruiyot", "Branch lead", "NBO"),
            Person(SHARED_USER, "Grace Mwangi", "auditor"),
        ),
        (("NBO", "Nairobi branch", "Nairobi"), ("MSA", "Mombasa branch", "Mombasa")),
    ),
    SeedTenant(
        "lakeside-traders",
        "Lakeside Traders Ltd (fictional)",
        Person("owner@lakeside.example", "Joseph Omondi", "tenant_owner"),
        (
            *_people("lakeside.example"),
            Person("branch@lakeside.example", "Mercy Adhiambo", "Branch lead", "NBO"),
            Person(SHARED_USER, "Grace Mwangi", "field_marketer"),
        ),
        (("NBO", "Nairobi depot", "Nairobi"), ("KSM", "Kisumu depot", "Kisumu")),
    ),
)
NEEDS_MFA = {"tenant_owner", "tenant_administrator", "accountant", "auditor"}


def _accept(invitation_id: UUID, tenant_id: UUID, person: Person, password: str, totp: str) -> UUID:
    token = crypto.new_token()
    with uow("app", tenant_id=tenant_id) as db:
        db.get_one(Invitation, invitation_id).token_hash = crypto.sha256(token)
    with uow("auth") as db:
        existing = db.execute(select(User.id).where(User.email == person.email)).scalar_one_or_none()
    principal = Principal(uuid4(), existing, None, False, "web", "") if existing else None
    with uow("auth", invitation_hash=crypto.sha256(token)) as db:
        body = InvitationAcceptIn(token=token, full_name=person.name, password=password)
        identity.accept_invitation(db, body, principal)
    with uow("auth") as db:
        user = db.execute(select(User).where(User.email == person.email)).scalar_one()
        if person.role in NEEDS_MFA and not user.mfa_enabled:
            add_mfa(user.id, totp, db)
        return user.id


def _invite(ctx: TenantContext, person: Person, roles: dict[str, UUID], branches: dict[str, UUID]) -> UUID:
    branch_id = branches[person.branch] if person.branch else None
    scope = RoleAssignment(
        role_id=roles[person.role], scope_type="branch" if branch_id else "tenant", branch_id=branch_id
    )
    return access.create_invitation(ctx, InvitationIn(email=person.email, roles=[scope])).id


def _context(tenant_id: UUID, user_id: UUID, db: Session) -> TenantContext:
    return resolve(db, Principal(uuid4(), user_id, tenant_id, True, "web", ""))


def _seed_research(t: SeedTenant, tenant_id: UUID, owner_id: UUID, branches: dict[str, UUID]) -> None:
    """Fictional products, shops and prices. They only make the screens useful; they are not market data."""
    with uow("auth") as db:
        people = {
            role: db.execute(
                select(User.id).where(User.email == f"{role}@{t.owner.email.split('@')[1]}")
            ).scalar_one()
            for role in ("marketer", "supervisor")
        }
    with uow("app", tenant_id=tenant_id, user_id=owner_id) as db:
        ctx = _context(tenant_id, owner_id, db)
        catalogue.add_starter_categories(ctx)
        categories = {c.name: c.id for c in catalogue.list_categories(ctx)}
        cloth = catalogue.create_product(
            ctx, ProductIn(category_id=categories["Microfibre and cleaning"], name="Microfibre cloth")
        )
        variant = catalogue.create_variant(
            ctx,
            cloth,
            VariantIn(
                name="40 x 40 cm, 300 GSM",
                sku="MF-4040-300",
                base_unit_code="piece",
                attributes={"gsm": 300, "length_cm": 40, "width_cm": 40},
                packs=[
                    PackIn(unit_code="pack", factor=Decimal(10)),
                    PackIn(unit_code="carton", factor=Decimal(200)),
                ],
            ),
        )
        tape = catalogue.create_product(
            ctx, ProductIn(category_id=categories["Packaging tape"], name="Clear packing tape")
        )
        tape_variant = catalogue.create_variant(
            ctx,
            tape,
            VariantIn(
                name="48 mm x 100 m",
                sku="TP-48-100",
                base_unit_code="piece",
                attributes={"width_mm": 48, "length_m": 100},
                packs=[PackIn(unit_code="carton", factor=Decimal(36))],
            ),
        )
        town = t.branches[1][2]
        shops = [
            customers.insert_customer(
                ctx,
                CustomerBase(
                    name=f"{name} (fictional)",
                    business_type=kind,
                    town=place,
                    branch_id=branches[t.branches[i][0]],
                ),
            ).id
            for name, kind, place, i in (
                ("Upendo Car Wash", "workshop", "Nairobi", 0),
                ("Jirani Hardware", "hardware_store", "Nairobi", 0),
                ("Baraka Cleaning Supplies", "wholesaler", town, 1),
            )
        ]
        marketer = db.execute(
            select(Membership.id).where(Membership.user_id == people["marketer"])
        ).scalar_one()
        customers.assign(ctx, CustomerAssignmentIn(membership_id=marketer, town="Nairobi"))
        _seed_opportunities(ctx, variant, tape_variant)
    for i, (shop, price) in enumerate(((shops[0], "45"), (shops[1], "42.50"))):
        with uow("app", tenant_id=tenant_id, user_id=people["marketer"]) as db:
            ctx = _context(tenant_id, people["marketer"], db)
            body = SurveySubmit(
                id=uuid4(),
                tenant_id=tenant_id,
                user_id=people["marketer"],
                schema_version=1,
                revision=1,
                source="web",
                customer_id=shop,
                visited_at=datetime.now(UTC) - timedelta(days=2 + i),
                observations=[
                    ObservationIn(
                        category_id=categories["Microfibre and cleaning"],
                        variant_id=variant,
                        currency="KES",
                        tax_basis="included",
                        price_level="retail",
                        unit_code="piece",
                        buying_price=Decimal(price),
                        monthly_demand=Decimal(120),
                        willingness=4,
                        purchase_frequency="monthly",
                    ),
                    ObservationIn(
                        category_id=categories["Packaging tape"],
                        variant_id=tape_variant,
                        currency="KES",
                        tax_basis="included",
                        price_level="retail",
                        unit_code="piece",
                        buying_price=Decimal(120),
                        monthly_demand=Decimal(40),
                        willingness=3,
                    ),
                ],
            )
            research.submit(ctx, body)
        if i == 0:
            with uow("app", tenant_id=tenant_id, user_id=people["supervisor"]) as db:
                research.review(_context(tenant_id, people["supervisor"], db), body.id, 1, reason=None)


def _seed_opportunities(ctx: TenantContext, cloth: UUID, tape: UUID) -> None:
    """Invented suppliers, offers and assumptions, only to give the ranking something to work with."""
    today = sourcing.today(ctx)
    offers = (
        ("Coastal Import Agents (fictional)", "KE", cloth, "31.50", "0", "LOCAL", "", 5, 200),
        ("Example Textiles (fictional)", "CN", cloth, "19", "7.25", "CIF", "Mombasa", 45, 5000),
        ("Example Textiles (fictional)", "CN", tape, "58", None, "FOB", "Ningbo", 50, 3600),
        ("Coastal Import Agents (fictional)", "KE", tape, "84", "2", "LOCAL", "", 4, 72),
    )
    suppliers: dict[str, UUID] = {}
    for name, country, variant, price, extra, term, place, days, minimum in offers:
        if name not in suppliers:
            suppliers[name] = sourcing.create_supplier(ctx, SupplierIn(name=name, country_code=country))
        sourcing.add_quote(
            ctx,
            QuoteIn(
                supplier_id=suppliers[name],
                variant_id=variant,
                quoted_on=today - timedelta(days=3),
                currency="KES",
                unit_code="piece",
                unit_price=Decimal(price),
                minimum_order=Decimal(minimum),
                incoterm=term,
                named_place=place,
                lead_time_days=days,
                extra_cost_per_unit=None if extra is None else Decimal(extra),
                meets_specification=True if variant == cloth else None,
            ),
        )
    opportunities.rate_product(ctx, cloth, RatingIn(competition=3, handling=5))
    # The tax rate is an example value entered as a user would. Check the real one before use.
    setup = opportunities.DEFAULT_SETUP.model_dump(include=set(SetupIn.model_fields))
    opportunities.save_setup(
        ctx, SetupIn(**{**setup, "sales_tax_percent": Decimal(16), "monthly_fixed_costs": Decimal(1500)})
    )
    ai.save_ai_settings(
        ctx,
        AiSettingsIn(
            version=0, enabled=True, share_remarks=False, monthly_token_limit=500_000, acknowledged=True
        ),
    )


def _seed_supply(t: SeedTenant, tenant_id: UUID, owner_id: UUID, branches: dict[str, UUID]) -> None:
    """One local order that arrived and one import on its way. Invented figures; no duty rates are seeded."""
    with uow("auth") as db:
        address = f"procurement@{t.owner.email.split('@')[1]}"
        buyer_id = db.execute(select(User.id).where(User.email == address)).scalar_one()

    def order(sku: str, supplier: str, quantity: int, price: str, term: str, place: str, days: int) -> UUID:
        with uow("app", tenant_id=tenant_id, user_id=buyer_id) as db:
            ctx = _context(tenant_id, buyer_id, db)
            variant = db.execute(select(Variant.id).where(Variant.sku == sku)).scalar_one()
            vendor = db.execute(select(Supplier.id).where(Supplier.name.startswith(supplier))).scalar_one()
            line = OrderItemIn(
                variant_id=variant, unit_code="piece", quantity=Decimal(quantity), unit_price=Decimal(price)
            )
            order_id = purchasing.create_order(
                ctx,
                OrderIn(
                    supplier_id=vendor, currency="KES", incoterm=term, named_place=place, items=[line],
                    deposit_percent=Decimal(30) if place else None,
                    expected_on=sourcing.today(ctx) + timedelta(days=days),
                ),
            )  # fmt: skip
            purchasing.submit_order(ctx, order_id, 1)
        with uow("app", tenant_id=tenant_id, user_id=owner_id) as db:
            purchasing.approve_order(_context(tenant_id, owner_id, db), order_id, 1)
        return order_id

    with uow("app", tenant_id=tenant_id, user_id=owner_id) as db:
        ctx = _context(tenant_id, owner_id, db)
        stores = [
            inventory.create_warehouse(
                ctx, WarehouseIn(branch_id=branches[code], code=code, name=f"{town} store")
            )
            for code, _, town in t.branches
        ]
        inventory.create_bin(ctx, stores[0], BinIn(code="A-01"))

    local = order("TP-48-100", "Coastal", 360, "84", "LOCAL", "", 0)
    abroad = order("MF-4040-300", "Example", 5000, "19", "FOB", "Shanghai", 30)
    with uow("app", tenant_id=tenant_id, user_id=owner_id) as db:
        ctx = _context(tenant_id, owner_id, db)
        day = sourcing.today(ctx)
        (item,) = purchasing.order_items(ctx, [local])
        purchasing.receive(
            ctx,
            ReceiptIn(
                order_id=local, received_on=day, warehouse_id=stores[0],
                items=[
                    ReceiptItemIn(
                        order_item_id=item.id, received=Decimal(360), rejected=Decimal(4),
                        rejection_reason="Crushed cartons",
                    )
                ],
            ),
        )  # fmt: skip
        purchasing.record_payment(
            ctx,
            abroad,
            PaymentIn(kind="deposit", amount=Decimal(28500), paid_on=day, reference="Bank transfer 0001"),
        )
    with uow("app", tenant_id=tenant_id, user_id=buyer_id) as db:
        ctx = _context(tenant_id, buyer_id, db)
        shipment = imports.create_shipment(
            ctx,
            ShipmentIn(
                mode="sea", carrier="Example Line (fictional)", transport_reference="BL-0001",
                origin="Shanghai",
                destination="Mombasa", expected_arrival=day + timedelta(days=21),
            ),
        )  # fmt: skip
        (item,) = purchasing.order_items(ctx, [abroad])
        goods = ShipmentItemIn(order_item_id=item.id, quantity=Decimal(5000), weight_kg=Decimal(250))
        imports.set_items(ctx, shipment, ShipmentItemsPut(version=1, items=[goods]))
        imports.add_event(ctx, shipment, EventIn(kind="departed", occurred_on=day - timedelta(days=9)))
        for kind, text, amount in (
            ("freight", "Sea freight, quoted", 21000),
            ("insurance", "Cargo cover", 900),
        ):
            imports.add_cost(
                ctx,
                shipment,
                CostIn(
                    kind=kind, description=text, stage="estimate", amount=Decimal(amount), currency="KES",
                    incurred_on=day,
                ),
            )  # fmt: skip


def _seed_stock(t: SeedTenant, tenant_id: UUID, owner_id: UUID) -> None:
    """Opening stock counted by the store and approved by the owner, a transfer on its way and a
    reservation."""
    with uow("auth") as db:
        address = f"warehouse@{t.owner.email.split('@')[1]}"
        keeper_id = db.execute(select(User.id).where(User.email == address)).scalar_one()

    with uow("app", tenant_id=tenant_id, user_id=owner_id) as db:
        ctx = _context(tenant_id, owner_id, db)
        stores = {w.code: w.id for w in db.execute(select(Warehouse)).scalars()}
        main, other = (stores[code] for code, _, _ in t.branches[:2])
        bins = {(b.warehouse_id, b.code): b.id for b in db.execute(select(Bin)).scalars()}
        skus = {v.sku: v.id for v in db.execute(select(Variant)).scalars()}
        opening = inventory.submit_adjustment(
            ctx,
            AdjustmentIn(
                warehouse_id=main, kind="opening", reason="Counted when TradeIntel was introduced",
                items=[
                    AdjustmentItemIn(
                        variant_id=skus["MF-4040-300"], bin_id=bins[main, "A-01"], quantity=Decimal(1200),
                        unit_cost=Decimal("21.50"),
                    )
                ],
            ),
        )  # fmt: skip
    with uow("app", tenant_id=tenant_id, user_id=keeper_id) as db:
        ctx = _context(tenant_id, keeper_id, db)
        inventory.decide_adjustment(ctx, opening, approve=True, note="")
        for sku, minimum, target in (("MF-4040-300", 1500, 6000), ("TP-48-100", 100, 400)):
            rule = RuleIn(
                warehouse_id=main, variant_id=skus[sku], minimum=Decimal(minimum), target=Decimal(target)
            )
            inventory.set_rule(ctx, rule)
        line = TransferLineIn(variant_id=skus["MF-4040-300"], quantity=Decimal(200))
        body = TransferIn(from_warehouse_id=main, to_warehouse_id=other, note="For the coast", lines=[line])
        inventory.send_transfer(ctx, inventory.request_transfer(ctx, body))
        inventory.reserve(
            ctx,
            ReservationIn(
                variant_id=skus["TP-48-100"], warehouse_id=main, quantity=Decimal(36),
                note="Promised by phone (fictional)", expires_on=sourcing.today(ctx) + timedelta(days=14),
            ),
        )  # fmt: skip


def _seed_sales(t: SeedTenant, tenant_id: UUID, owner_id: UUID) -> None:
    """A price list, an invoiced and partly paid order, one that waits for approval and a quotation.

    The tax rate is made up, like everything else here. TradeIntel supplies none.
    """
    with uow("auth") as db:
        people = {
            role: db.execute(
                select(User.id).where(User.email == f"{role}@{t.owner.email.split('@')[1]}")
            ).scalar_one()
            for role in ("accounts", "sales", "attendant")
        }

    def acting(user_id: UUID) -> Any:
        return uow("app", tenant_id=tenant_id, user_id=user_id)

    with acting(people["accounts"]) as db:
        ctx = _context(tenant_id, people["accounts"], db)
        day = sourcing.today(ctx)
        skus = {v.sku: v.id for v in db.execute(select(Variant)).scalars()}
        cloth, tape = skus["MF-4040-300"], skus["TP-48-100"]
        rate = TaxRateIn(
            code="DEMO", name="Made-up demonstration rate", percent=Decimal(10), effective_from=day,
            source="Invented for the demonstration data. Not a real tax rate",
        )  # fmt: skip
        settings.add_rate(ctx, rate)
        settings.set_settings(
            ctx,
            SettingsIn(
                legal_name=t.name,
                address="1 Example Street, Nairobi",
                tax_pin="P000000000X",
                phone="0700 000 000",
                payment_details="Demonstration only. Do not pay.",
                charges_tax=True,
                default_tax_code="DEMO",
                max_discount_percent=Decimal(5),
                version=0,
            ),
        )
        trade = settings.create_list(ctx, PriceListIn(name="Trade", includes_tax=False, is_default=True))
        for variant, unit, price in (
            (cloth, "piece", "42"),
            (cloth, "carton", "7600"),
            (tape, "carton", "4300"),
        ):
            body = PriceIn(variant_id=variant, unit_code=unit, price=Decimal(price), effective_from=day)
            settings.set_price(ctx, trade.id, body)
        shops = {
            c.name.split(" (")[0]: c.id
            for c in db.execute(select(Customer).where(Customer.tenant_id == tenant_id)).scalars()
        }
        wash, hardware = shops["Upendo Car Wash"], shops["Jirani Hardware"]
        settings.set_terms(
            ctx, wash, TermsIn(payment_days=30, credit_limit=Decimal(50000), billing_name="", version=0)
        )
        settings.set_terms(ctx, hardware, TermsIn(payment_days=14, credit_limit=Decimal(5000), version=0))
    with acting(owner_id) as db:
        ctx = _context(tenant_id, owner_id, db)
        rep = db.execute(select(Membership.id).where(Membership.user_id == people["sales"])).scalar_one()
        customers.assign(ctx, CustomerAssignmentIn(membership_id=rep, town="Nairobi"))
        main = db.execute(select(Warehouse.id).where(Warehouse.code == t.branches[0][0])).scalar_one()
    with acting(people["sales"]) as db:
        ctx = _context(tenant_id, people["sales"], db)

        def order(customer: UUID, unit: str, quantity: int, discount: int = 0) -> UUID:
            line = LineIn(
                variant_id=cloth,
                unit_code=unit,
                quantity=Decimal(quantity),
                discount_percent=Decimal(discount),
            )
            body = SalesOrderIn(
                customer_id=customer, warehouse_id=main, deliver_to="Shop 4 (fictional)", items=[line]
            )
            new = orders.create_order(ctx, body)
            orders.submit_order(ctx, new, 1)
            return new

        first = order(wash, "piece", 300)
        order(hardware, "carton", 2, 8)
        lines = [LineIn(variant_id=tape, unit_code="carton", quantity=Decimal(3))]
        offer = orders.create_quotation(
            ctx, QuotationIn(customer_id=wash, note="Delivery included", items=lines)
        )
        orders.send_quotation(ctx, offer, 1)
    with acting(people["attendant"]) as db:
        ctx = _context(tenant_id, people["attendant"], db)
        parcel = deliveries.create_delivery(ctx, DeliveryIn(order_id=first))
        deliveries.pack(ctx, parcel)
        deliveries.dispatch(ctx, parcel, DispatchIn(carrier="Own van"))
        deliveries.mark_delivered(ctx, parcel, DeliveredIn(delivered_on=day))
    with acting(people["accounts"]) as db:
        ctx = _context(tenant_id, people["accounts"], db)
        total = billing.draft(ctx, db.get_one(SalesOrder, first)).amount.total
        billing.issue_invoice(ctx, InvoiceIn(order_id=first, total=total))
        billing.record_payment(
            ctx,
            CustomerPaymentIn(
                customer_id=wash,
                amount=Decimal(8000),
                method="mpesa",
                reference="DEMO000001",
                received_on=day,
            ),
        )


def _seed_books(t: SeedTenant, tenant_id: UUID, owner_id: UUID) -> None:
    """Capital, a paid and a new expense, a bank statement, and the sandboxes with a payment nobody
    claimed yet."""
    with uow("auth") as db:
        address = f"accounts@{t.owner.email.split('@')[1]}"
        books_id = db.execute(select(User.id).where(User.email == address)).scalar_one()

    def acting(user_id: UUID) -> Any:
        return uow("app", tenant_id=tenant_id, user_id=user_id)

    with acting(books_id) as db:
        ctx = _context(tenant_id, books_id, db)
        day = sourcing.today(ctx)
        accounting.start(ctx, StartIn())
        account = {a.code: a.id for a in db.execute(select(Account)).scalars()}
        capital = JournalIn(
            entry_on=day, description="Money put in by the owners",
            lines=[
                JournalLineIn(account_id=account["1020"], amount=Decimal(2_500_000)),
                JournalLineIn(account_id=account["3000"], amount=Decimal(-2_500_000)),
            ],
        )  # fmt: skip
        journal = accounting.propose(ctx, capital)

        def spend(code: str, payee: str, what: str, net: int, reference: str) -> UUID:
            return accounting.create_expense(
                ctx,
                ExpenseIn(
                    account_id=account[code], payee=payee, description=what, reference=reference,
                    expense_on=day, due_on=day + timedelta(days=10), net=Decimal(net),
                ),
            )  # fmt: skip

        rent = spend("6000", "Mfano Properties", "Rent of the store", 45_000, "RENT-01")
        wages = spend("6010", "Casual workers", "Unloading of a container", 6_000, "")
        spend("6020", "Safari Fuel Station", "Diesel for deliveries", 7_350, "F-1182")
    with acting(owner_id) as db:
        ctx = _context(tenant_id, owner_id, db)
        accounting.decide_journal(ctx, journal, approve=True, note="")
        for expense in (rent, wages):
            accounting.decide_expense(ctx, expense, approve=True, note="")
        fiscal.set_active(ctx, True)
        fiscal.set_code(ctx, FiscalCodeIn(tax_code="DEMO", code="B"))
        line, _ = payments.create(ctx, ConnectionIn(name="Paybill (sandbox)"))
        payments.simulate(ctx, line.id, SimulateIn(amount=Decimal(1500), account_reference="Jirani"))
    with acting(books_id) as db:
        ctx = _context(tenant_id, books_id, db)
        accounting.pay(
            ctx,
            DisbursementIn(
                expense_id=rent, amount=Decimal(45_000), money_account_id=account["1020"], paid_on=day,
                reference="FT0045",
            ),
        )  # fmt: skip
        posting.post_all(ctx)
        text = f"Date,Reference,Amount\n{day},FT0045,-45000\n{day},CHARGES,-120\n{day},CAPITAL,2500000\n"
        bank.import_statement(
            ctx,
            StatementIn(
                account_id=account["1020"],
                content=text,
                date_column=0,
                date_format="ymd",
                reference_column=1,
                amount_column=2,
            ),
        )


NOTICES = {
    "en": (
        "We are {name}. We write down your name and telephone number to call you about our products, and "
        "nobody else gets them. We delete them 12 months after our last contact. You can ask at any time "
        "what we keep, have it corrected or deleted: tell the person who visits you, or write to {email}."
    ),
    "sw": (
        "Sisi ni {name}. Tunaandika jina lako na namba yako ya simu ili tukupigie kuhusu bidhaa zetu, na "
        "hatumpi mtu mwingine. Tunazifuta miezi 12 baada ya mawasiliano ya mwisho. Unaweza kuuliza wakati "
        "wowote tunachohifadhi, kirekebishwe au kifutwe: mwambie anayekutembelea, au andika kwa {email}."
    ),
}
PROCESSING = (
    {
        "name": "Visits to shops",
        "purpose": "To learn what shops buy and to follow up",
        "basis": "legitimate_interests",
        "people": "Owners and buyers of shops",
        "data": "Name, role, telephone, place if they agree",
        "kept_for": "12 months",
    },
    {
        "name": "Invoices and deliveries",
        "purpose": "To sell and deliver goods, and to keep books",
        "basis": "legal_obligation",
        "people": "Customers and people who sign for goods",
        "data": "Name, address, tax PIN",
        "kept_for": "as long as tax law requires",
    },
)


def _seed_account(t: SeedTenant, tenant_id: UUID, owner_id: UUID, admin_id: UUID) -> None:
    """What the organisation and TradeIntel have to do with each other, and privacy."""
    now = datetime.now(UTC).date()
    first = now.replace(day=1)
    with uow("platform", user_id=admin_id) as db:
        charge = ChargeIn(
            description="Use of TradeIntel (fictional)",
            period_from=first,
            period_to=first + timedelta(days=27),
            amount=Decimal("7500"),
            currency="KES",
            due_on=first + timedelta(days=30),
        )
        charges.create_charge(db, admin_id, tenant_id, charge)
        why = "Ticket 41: a stock count shows the wrong quantity (fictional)"
        support.ask(db, admin_id, tenant_id, SupportIn(reason=why, areas=["stock"], hours=8))
    with uow("app", tenant_id=tenant_id, user_id=owner_id) as db:
        ctx = _context(tenant_id, owner_id, db)
        for language, text in NOTICES.items():
            body = {"language": language, "text": text.format(name=t.name, email=t.owner.email)}
            privacy.publish_notice(ctx, privacy.NoticeIn.model_validate(body))
        asked = privacy.PrivacyRequestIn(
            kind="access",
            person="Halima Otieno (fictional)",
            contact="+254700000009",
            details="Asked at the shop what we keep about her",
            received_on=now,
        )
        privacy.create_request(ctx, asked)
        for entry in PROCESSING:
            privacy.save_activity(ctx, privacy.ActivityIn.model_validate(entry))


def _seed_plan(admin_id: UUID) -> None:
    body = {"code": "growth", "name": "Growth (fictional)", "seat_limit": 25, "storage_mb": 10240}
    with uow("platform", user_id=admin_id) as db:
        if db.get(Plan, "growth") is None:
            charges.create_plan(db, admin_id, PlanIn.model_validate({**body, "ai_monthly_tokens": 3_000_000}))


def seed() -> None:
    password, totp = os.environ["TI_SEED_PASSWORD"], os.environ["TI_SEED_TOTP_SECRET"]
    admin_id = grant_platform_admin(PLATFORM_ADMIN, "Platform Administrator (fictional)", password, totp)
    _seed_plan(admin_id)
    for t in TENANTS:
        with uow("platform", user_id=admin_id) as db:
            if db.execute(select(Tenant.id).where(Tenant.slug == t.slug)).first():
                print(f"{t.name}: already present")
                continue
            tenant_id = provision_tenant(
                db,
                admin_id,
                TenantCreate(
                    name=t.name, slug=t.slug, owner_email=t.owner.email, plan_code="growth", trial_days=0
                ),
            )
        with uow("app", tenant_id=tenant_id) as db:
            owner_invitation = db.execute(select(Invitation.id)).scalar_one()
        owner_id = _accept(owner_invitation, tenant_id, t.owner, password, totp)

        principal = Principal(uuid4(), owner_id, tenant_id, True, "web", "")
        with uow("app", tenant_id=tenant_id, user_id=owner_id) as db:
            ctx = resolve(db, principal)
            branches = {
                code: tenancy.create_branch(ctx, BranchIn(code=code, name=name, town=town)).id
                for code, name, town in t.branches
            }
            lead = RoleIn(
                name="Branch lead",
                description="Maintains one branch",
                permissions={"tenant:read_own", "branch:read_all", "branch:update"},
            )
            access.create_role(ctx, lead)
        for person in t.people:
            with uow("app", tenant_id=tenant_id, user_id=owner_id) as db:
                ctx = resolve(db, principal)
                roles = {r.system_key or r.name: r.id for r in db.execute(select(Role)).scalars()}
                invitation_id = _invite(ctx, person, roles, branches)
            _accept(invitation_id, tenant_id, person, password, totp)
        _seed_research(t, tenant_id, owner_id, branches)
        _seed_supply(t, tenant_id, owner_id, branches)
        _seed_stock(t, tenant_id, owner_id)
        _seed_sales(t, tenant_id, owner_id)
        _seed_books(t, tenant_id, owner_id)
        _seed_account(t, tenant_id, owner_id, admin_id)
        print(f"{t.name}: 1 owner, {len(t.people)} members, {len(branches)} branches")
    print("Passwords are TI_SEED_PASSWORD in .env. For MFA codes run: make totp")


__all__ = ["PLATFORM_ADMIN", "SHARED_USER", "TENANTS", "seed"]
