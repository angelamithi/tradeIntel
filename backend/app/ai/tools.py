"""What an agent can do: read, narrowly, as the person who asked.

The model is assumed to be controlled by whatever it reads, so nothing here trusts it. Each call checks the
agent's list, the arguments and the person's current permissions, in a new transaction with their own context.
There is no tool that writes, takes a tenant or an ID, runs SQL or opens an address.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import func, or_, select

from app.ai.answer import Fact, schema
from app.ai.provider import ToolSpec
from app.ai.redaction import redact
from app.core.pagination import PageParams
from app.domains.accounting import reports as accounts
from app.domains.catalogue.models import Product, Variant
from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.dashboard.finance import finance
from app.domains.dashboard.sales import sales
from app.domains.imports import service as imports
from app.domains.imports.models import Shipment
from app.domains.inventory import replenishment, reports
from app.domains.opportunities import service as opportunities
from app.domains.purchasing import service as purchasing
from app.domains.purchasing.models import PurchaseOrder
from app.domains.research import service as research
from app.domains.research.models import Observation, Survey
from app.domains.sales import billing
from app.domains.sales.common import order_items, progress
from app.domains.sales.models import Invoice, InvoiceItem, SalesOrder
from app.domains.sourcing import service as sourcing
from app.domains.sourcing.models import Supplier
from app.security.authz import TenantContext

MAX_RESULT_CHARS = 12_000
MAX_FACTS = 400
REMARK_CHARS = 200


class ToolDenied(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Workbook:
    """Facts handed out in one request. References mean nothing outside it, so an ID cannot be smuggled in."""

    facts: dict[str, Fact] = field(default_factory=dict)
    products: dict[str, UUID] = field(default_factory=dict)
    shipments: dict[str, UUID] = field(default_factory=dict)
    fresh: list[Fact] = field(default_factory=list)
    typed: set[str] = field(default_factory=set)  # Facts that hold text somebody typed

    def start(self) -> None:
        self.fresh = []

    def add(
        self, label: str, value: object, source: tuple[str, UUID | None], *, unit: str = "",
        about: str | None = None, supplier: str | None = None, hidden: bool = False,
    ) -> str | None:  # fmt: skip
        if value is None or len(self.facts) >= MAX_FACTS:
            return None
        ref = f"F{len(self.facts) + 1}"
        fact = Fact(
            ref=ref, label=label, value=_plain(value), unit=unit, about=about, supplier=supplier,
            hidden=hidden, source_type=source[0],
            source_id=str(source[1]) if source[1] else None,
        )  # fmt: skip
        self.facts[ref] = fact
        self.fresh.append(fact)
        if isinstance(value, str):
            self.typed.add(ref)
        return ref

    def product(self, variant_id: UUID, label: str) -> str:
        for ref, known in self.products.items():
            if known == variant_id:
                if self.facts[ref] not in self.fresh:
                    self.fresh.append(self.facts[ref])
                return ref
        ref = f"P{len(self.products) + 1}"
        self.products[ref] = variant_id
        self.typed.add(ref)
        fact = Fact(ref=ref, label="Product", value=label, source_type="product", source_id=str(variant_id))
        self.facts[ref] = fact
        self.fresh.append(fact)
        return ref

    def shipment(self, shipment_id: UUID, number: str) -> str:
        ref = next((r for r, known in self.shipments.items() if known == shipment_id), None)
        if ref is None:
            ref = f"S{len(self.shipments) + 1}"
            self.shipments[ref] = shipment_id
            self.facts[ref] = Fact(
                ref=ref, label="Shipment", value=number, source_type="shipment", source_id=str(shipment_id)
            )
        if self.facts[ref] not in self.fresh:
            self.fresh.append(self.facts[ref])
        return ref

    def for_model(self) -> dict[str, Any]:
        """New facts as data. Hidden ones, such as supplier names, go out as a reference only."""
        out: list[dict[str, str]] = []
        size = 0
        for f in self.fresh:
            item = {"ref": f.ref, "label": f.label}
            if f.hidden:
                item["value"] = "(hidden from you, use the reference)"
            else:
                item["value"] = redact(f.value) if f.ref in self.typed else f.value
            if f.unit:
                item["unit"] = f.unit
            if f.about:
                item["about"] = f.about
            if f.supplier:
                item["supplier"] = f.supplier
            size += len(json.dumps(item))
            if size > MAX_RESULT_CHARS:
                return {"facts": out, "note": "Shortened. Ask for less."}
            out.append(item)
        return {"facts": out}


def _plain(value: object) -> str:
    if isinstance(value, Decimal):
        # As on the screens: cents are enough from one upwards.
        value = value.quantize(Decimal("0.01") if abs(value) >= 1 else Decimal("0.0001"), ROUND_HALF_UP)
        text = f"{value:,f}"
        return text.rstrip("0").rstrip(".") if "." in text else text
    return str(value)


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


ProductRef = Annotated[str, StringConstraints(pattern=r"^P\d{1,3}$")]
Days = Annotated[int, Field(ge=1, le=365)]


class FindArgs(Args):
    text: Annotated[str, StringConstraints(max_length=60)] = ""


class RankArgs(Args):
    limit: Annotated[int, Field(ge=1, le=10)] = 5
    days: Days = 180


class DaysArgs(Args):
    days: Days = 180


class ProductArgs(Args):
    product: ProductRef


class ShipmentArgs(Args):
    shipment: Annotated[str, StringConstraints(pattern=r"^S\d{1,3}$")]


class ProductDaysArgs(ProductArgs):
    days: Days = 180


def _variant(book: Workbook, ref: str) -> UUID:
    if ref not in book.products:
        raise ToolDenied("unknown_product")
    return book.products[ref]


def _find(ctx: TenantContext, book: Workbook, args: FindArgs) -> None:
    rows = ctx.db.execute(
        select(Variant.id, Product.name, Variant.name)
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(
            Variant.tenant_id == ctx.tenant_id,
            Variant.is_active,
            Product.is_active,
            or_(*(c.icontains(args.text, autoescape=True) for c in (Product.name, Variant.name))),
        )
        .order_by(func.lower(Product.name), func.lower(Variant.name), Variant.id)
        .limit(15)
    )
    for variant_id, product, name in rows:
        book.product(variant_id, f"{product}, {name}")


def _rank(ctx: TenantContext, book: Workbook, args: RankArgs) -> None:
    ranking = opportunities.rank(ctx, days=args.days)
    money = ranking.base_currency
    for r in ranking.items[: args.limit]:
        p, src = book.product(r.variant_id, r.product), ("opportunity", r.variant_id)
        for label, value, unit in (
            ("Rank", r.rank, ""),
            ("Score, with unknown parts counted as zero", r.score, "of 100"),
            ("Share of the score backed by information", r.coverage_percent, "%"),
            ("Confidence", r.confidence, ""),
            ("Unknown parts", ", ".join(r.missing) or "none", ""),
            ("Expected gross margin", r.margin_percent, "%"),
            ("Median price without tax", r.net_price, f"{money} per {r.base_unit_code}"),
            ("Estimated landed cost", r.unit_cost, f"{money} per {r.base_unit_code}"),
            ("Estimated demand per month", r.monthly_demand, r.base_unit_code),
            ("Businesses asked", r.businesses, ""),
        ):
            book.add(label, value, src, unit=unit, about=p)
        for name, s in (r.scenarios or {}).items():
            book.add(f"Gross profit per month, {name} scenario", s.gross_profit, src, unit=money, about=p)
            book.add(f"Capital required, {name} scenario", s.capital_required, src, unit=money, about=p)


def _approved(ctx: TenantContext, *columns: Any) -> Any:
    return (
        select(*columns)
        .select_from(Observation)
        .join(Survey, (Survey.tenant_id == Observation.tenant_id) & (Survey.id == Observation.survey_id))
        .where(
            Observation.tenant_id == ctx.tenant_id,
            Observation.superseded_at.is_(None),
            Survey.status == "approved",
            research.visible(ctx),
        )
    )


def _evidence(ctx: TenantContext, book: Workbook, args: ProductDaysArgs) -> None:
    variant_id = _variant(book, args.product)
    price = Observation.normal_buying_price
    group = (
        Observation.price_level, Observation.tax_basis, Observation.base_unit_code, Observation.base_currency
    )  # fmt: skip
    rows = ctx.db.execute(
        _approved(
            ctx, *group, func.count(Survey.customer_id.distinct()), func.min(price),
            func.percentile_disc(0.5).within_group(price), func.max(price),
            func.avg(Observation.willingness), func.max(Survey.visited_at),
        )
        .where(
            Observation.variant_id == variant_id,
            Survey.visited_at >= func.now() - func.make_interval(0, 0, 0, args.days),
        )
        .group_by(*group)
        .order_by(*group)
    )  # fmt: skip
    src = ("prices", variant_id)
    for level, tax, unit, money, businesses, low, mid, high, willing, latest in rows:
        kind, per = f"{level}, tax {tax}", f"{money} per {unit}"
        for label, value, shown in (
            (f"Businesses visited, {kind}", businesses, ""),
            (f"Lowest buying price, {kind}", low, per),
            (f"Median buying price, {kind}", mid, per),
            (f"Highest buying price, {kind}", high, per),
            ("Average willingness to buy", None if willing is None else round(willing, 1), "out of 5"),
            ("Latest visit", latest.date(), ""),
        ):
            book.add(label, value, src, unit=shown, about=args.product)


def _remarks(ctx: TenantContext, book: Workbook, args: ProductArgs) -> None:
    variant_id = _variant(book, args.product)
    rows = ctx.db.execute(
        _approved(ctx, Observation.pain_points, Survey.id)
        .where(Observation.variant_id == variant_id, Observation.pain_points != "")
        .order_by(Survey.visited_at.desc(), Observation.id)
        .limit(20)
    )
    for text, survey_id in rows:
        # Redacted for the reader too: a model could otherwise be used to show what a screen hides.
        book.add("Remark by a buyer", redact(text)[:REMARK_CHARS], ("survey", survey_id), about=args.product)


def _quotes(ctx: TenantContext, book: Workbook, args: ProductArgs) -> None:
    comparison = sourcing.compare(ctx, _variant(book, args.product))
    money, unit = comparison.base_currency, comparison.base_unit_code
    for q in comparison.quotes[:10]:
        p, src = book.product(q.variant_id, q.product), ("supplier_quote", q.id)
        name = book.add("Supplier", q.supplier_name, src, about=p, hidden=True)
        if name is None:
            return
        spec = {True: "meets", False: "does not meet", None: "not checked against"}[q.meets_specification]
        for label, value, shown in (
            ("Estimated landed cost", q.landed_cost_per_unit, f"{money} per {unit}"),
            ("Cost above the cheapest", q.difference_percent, "%"),
            ("Lead time", q.lead_time_days, "days"),
            ("Minimum order", q.minimum_order_units, unit),
            ("Cost of the minimum order", q.minimum_order_cost, money),
            ("Specification", f"{spec} the specification", ""),
            ("Unknown parts of the cost", ", ".join(q.missing) or None, ""),
        ):
            book.add(label, value, src, unit=shown, about=p, supplier=name)


def _orders(ctx: TenantContext, book: Workbook, _: Args) -> None:
    rows = ctx.db.execute(
        select(PurchaseOrder, Supplier.name, purchasing.TOTAL, purchasing.PAID, purchasing.LATE)
        .join(
            Supplier,
            (Supplier.tenant_id == PurchaseOrder.tenant_id) & (Supplier.id == PurchaseOrder.supplier_id),
        )
        .where(
            PurchaseOrder.tenant_id == ctx.tenant_id,
            PurchaseOrder.status.in_(("pending", "approved", "confirmed", "partially_received")),
        )
        .order_by(PurchaseOrder.expected_on.nulls_last(), PurchaseOrder.number)
        .limit(15)
    )
    for order, supplier, total, paid, late in rows:
        src = ("purchase_order", order.id)
        name = book.add("Supplier", supplier, src, hidden=True)
        for label, value, unit in (
            ("Order number", order.number, ""),
            ("Order status", order.status.replace("_", " "), ""),
            ("Order total", total, order.currency),
            ("Still to be paid", total - paid, order.currency),
            ("Goods expected", order.expected_on, ""),
            ("Late", "yes" if late else "no", ""),
        ):
            book.add(label, value, src, unit=unit, supplier=name)


def _shipments(ctx: TenantContext, book: Workbook, _: Args) -> None:
    rows = ctx.db.execute(
        select(Shipment)
        .where(Shipment.tenant_id == ctx.tenant_id, Shipment.status.not_in(("closed", "cancelled")))
        .order_by(Shipment.expected_arrival.nulls_last(), Shipment.number)
        .limit(15)
    ).scalars()
    for s in rows:
        ref, src = book.shipment(s.id, s.number), ("shipment", s.id)
        for label, value in (
            ("Shipment status", s.status.replace("_", " ")),
            ("Transport", s.mode),
            ("Customs", s.customs_status),
            ("Expected arrival", s.expected_arrival),
            ("Arrived", s.arrived_on),
        ):
            book.add(label, value, src, about=ref)


def _landed(ctx: TenantContext, book: Workbook, args: ShipmentArgs) -> None:
    if args.shipment not in book.shipments:
        raise ToolDenied("unknown_shipment")
    row = imports.get_shipment(ctx, book.shipments[args.shipment])
    c = imports.work_out(ctx, row, "absorb")
    src, money = ("shipment", row.id), c.base_currency
    for label, value in (
        ("Goods", c.goods), ("Charges", c.charges), ("Landed cost in total", c.total),
        ("Recoverable tax", c.recoverable), ("Money needed", c.cash_needed),
    ):  # fmt: skip
        book.add(label, value, src, unit=money, about=args.shipment)
    missing = ", ".join(b.replace("_", " ") for b in c.blockers)
    book.add("Still missing before it is final", missing or "nothing", src, about=args.shipment)
    for r in c.reconciliation:
        book.add(f"Real cost minus estimate, {r.kind}", r.difference, src, unit=money, about=args.shipment)
    for line in c.lines[:20]:
        p = book.product(line.variant_id, line.product)
        book.add("Landed cost", line.unit_cost, src, unit=f"{money} per {line.base_unit_code}", about=p)


def _stock(ctx: TenantContext, book: Workbook, _: Args) -> None:
    levels = reports.levels(ctx, PageParams(limit=25, cursor=None), None, "", False)
    money = ctx.tenant.base_currency
    for r in levels.items:
        p, src, unit = book.product(r.variant_id, r.product), ("stock", r.variant_id), r.base_unit_code
        for label, value, shown in (
            ("On hand", r.on_hand, unit),
            ("Available", r.available, unit),
            ("Reserved", r.reserved, unit),
            ("On hold or expired", r.blocked, unit),
            ("In transit between warehouses", r.in_transit, unit),
            ("Stock value at cost", r.value, money),
        ):
            book.add(label, value, src, unit=shown, about=p)


def _low(ctx: TenantContext, book: Workbook, _: Args) -> None:
    for r in reports.reorder(ctx, low_only=True, limit=20):
        p, src, unit = book.product(r.variant_id, r.product), ("stock", r.variant_id), r.base_unit_code
        for label, value in (
            (f"Available in {r.warehouse_name}", r.available),
            (f"Minimum in {r.warehouse_name}", r.minimum),
            (f"Missing up to the target in {r.warehouse_name}", r.shortfall),
            ("Already ordered, whole organisation", r.on_order),
        ):
            book.add(label, value, src, unit=unit, about=p)


def _customer(book: Workbook, customer_id: UUID, name: str) -> str | None:
    """Often a person's own name, so the model gets a reference only."""
    return book.add("Customer", name, ("customer", customer_id), hidden=True)


def _sales(ctx: TenantContext, book: Workbook, args: DaysArgs) -> None:
    part = sales(ctx, args.days)
    if part is None:
        return
    src, unit = ("sales", None), ctx.tenant.base_currency
    period = f"last {args.days} days"
    for label, value, u in (
        (f"Net sales, {period}", part.net_sales, unit),
        (f"Invoices, {period}", part.invoices, ""),
        (f"Gross profit, {period}", part.gross_profit, unit),
        (f"Gross margin, {period}", part.margin_percent, "%"),
        ("Owed by customers", part.receivable, unit),
        ("Of that overdue", part.overdue, unit),
        ("Orders waiting for approval", part.orders_waiting, ""),
        ("Orders not finished", part.orders_open, ""),
    ):
        book.add(label, value, src, unit=u)
    net = func.sum(InvoiceItem.net)
    rows = ctx.db.execute(
        select(InvoiceItem.variant_id, Product.name, Variant.name, Variant.base_unit_code, net,
               func.sum(InvoiceItem.quantity))
        .join(Invoice, (Invoice.tenant_id == InvoiceItem.tenant_id) & (Invoice.id == InvoiceItem.invoice_id))
        .join(Customer, (Customer.tenant_id == Invoice.tenant_id) & (Customer.id == Invoice.customer_id))
        .join(Variant, (Variant.tenant_id == InvoiceItem.tenant_id) & (Variant.id == InvoiceItem.variant_id))
        .join(Product, (Product.tenant_id == Variant.tenant_id) & (Product.id == Variant.product_id))
        .where(
            InvoiceItem.tenant_id == ctx.tenant_id, customers.visible(ctx),
            Invoice.issued_on >= sourcing.today(ctx) - timedelta(days=args.days),
        )
        .group_by(InvoiceItem.variant_id, Product.name, Variant.name, Variant.base_unit_code)
        .order_by(net.desc(), InvoiceItem.variant_id)
        .limit(10)
    )  # fmt: skip
    for variant_id, product, name, base, amount, quantity in rows:
        p = book.product(variant_id, f"{product}, {name}")
        book.add(f"Invoiced without tax, before credit notes, {period}", amount, src, unit=unit, about=p)
        book.add(f"Quantity invoiced, {period}", quantity, src, unit=base, about=p)


def _receivables(ctx: TenantContext, book: Workbook, _: Args) -> None:
    unit = ctx.tenant.base_currency
    for r in billing.ageing(ctx)[:10]:
        c, src = _customer(book, r["customer_id"], r["customer_name"]), ("customer", r["customer_id"])
        for label, value in (
            ("Owed", r["total"]),
            ("Not due yet", r["not_due"]),
            ("1 to 30 days late", r["days_1_30"]),
            ("31 to 60 days late", r["days_31_60"]),
            ("61 to 90 days late", r["days_61_90"]),
            ("More than 90 days late", r["days_over_90"]),
            ("Paid but not used for an invoice", r["unallocated"]),
        ):
            if value:
                book.add(label, value, src, unit=unit, about=c)


def _open_sales(ctx: TenantContext, book: Workbook, _: Args) -> None:
    rows = ctx.db.execute(
        select(SalesOrder, Customer.name)
        .join(
            Customer, (Customer.tenant_id == SalesOrder.tenant_id) & (Customer.id == SalesOrder.customer_id)
        )
        .where(
            SalesOrder.tenant_id == ctx.tenant_id,
            customers.visible(ctx),
            SalesOrder.status.in_(("submitted", "confirmed")),
        )
        .order_by(SalesOrder.created_at, SalesOrder.id)
        .limit(15)
    ).all()
    items = order_items(ctx, [o.id for o, _ in rows])
    done = progress(ctx, [o for o, _ in rows], items)
    for o, name in rows:
        c, src = _customer(book, o.customer_id, name), ("sales_order", o.id)
        mine = [done[i.id] for i in items if i.order_id == o.id]
        for label, value in (
            ("Order number", o.number),
            ("Order status", o.status),
            ("Goods missing", "yes" if any(p.missing > 0 for p in mine) else "no"),
            ("Something to invoice", "yes" if any(p.to_invoice > 0 for p in mine) else "no"),
        ):
            book.add(label, value, src, about=c)


def _buy(ctx: TenantContext, book: Workbook, _: Args) -> None:
    """The same figures as the page. The model explains them, it does not work them out."""
    for s in replenishment.suggest(ctx)[:12]:
        if s.reason not in ("buy", "no_lead_time", "short_history"):
            continue
        p, src = book.product(s.variant_id, s.product), ("stock", s.variant_id)
        words = {
            "buy": "buy now",
            "no_lead_time": "delivery time unknown",
            "short_history": "too few days of sales",
        }
        for label, value, u in (
            ("Suggestion", words[s.reason], ""),
            ("Suggested quantity", s.suggested, s.base_unit_code),
            ("Sold per day, last 90 days", s.per_day, s.base_unit_code),
            ("Lasts, with what is on order", s.lasts_days, "days"),
            ("Delivery time", s.lead_days, "days"),
            ("On order", s.on_order, s.base_unit_code),
            ("Enough sales for a good guess", "yes" if s.is_reliable else "no", ""),
            ("Cost of it, estimate", s.order_cost, ctx.tenant.base_currency),
        ):
            if value is not None:
                book.add(label, value, src, unit=u, about=p)


def _finance(ctx: TenantContext, book: Workbook, args: DaysArgs) -> None:
    part = finance(ctx, args.days)
    if part is None:
        return
    src, unit, period = ("finance", None), ctx.tenant.base_currency, f"last {args.days} days"
    for label, value in (
        (f"Net sales, {period}", part.net_sales),
        (f"Gross profit, {period}", part.gross_profit),
        (f"Running costs, {period}", part.operating_expenses),
        (f"Operating profit, {period}", part.operating_profit),
        *((f"Money in {m.account}", m.balance) for m in part.money),
        ("Owed to suppliers and others", part.payable),
        ("Of that late, as far as due dates are known", part.payable_late),
    ):
        book.add(label, value, src, unit=unit)
    book.add("Records waiting for a decision", part.waiting, src)
    day = sourcing.today(ctx)
    p = accounts.profit(ctx, day - timedelta(days=args.days), day, compare=False)
    for x in sorted(p.expenses, key=lambda x: -x.amount)[:8]:
        book.add(f"Cost, {x.account}, {period}", x.amount, src, unit=unit)


def _payables(ctx: TenantContext, book: Workbook, _: Args) -> None:
    """Numbers of the records only. Who is paid can be a person, so the name stays here."""
    for x in accounts.payables(ctx)[:15]:
        who = book.add("Paid to", x.payee, ("payable", None), hidden=True)
        for label, value, u in (
            ("Number", x.number, ""),
            ("Open", x.open, x.currency),
            ("Due" if x.has_due_date else "Since", x.day.isoformat(), ""),
        ):
            book.add(label, value, ("payable", None), unit=u, about=who)


@dataclass(frozen=True)
class Tool:
    description: str
    permission: str
    args: type[Args]
    run: Callable[[TenantContext, Workbook, Any], None]
    needs_remarks: bool = False


TOOLS: dict[str, Tool] = {
    "find_products": Tool("Find products by a part of their name", "catalogue:read_all", FindArgs, _find),
    "rank_opportunities": Tool(
        "Best product opportunities with score, margin, demand and scenarios",
        "opportunity:read_all",
        RankArgs,
        _rank,
    ),
    "product_evidence": Tool(
        "Prices and interest found in approved surveys for one product",
        "survey:read_all",
        ProductDaysArgs,
        _evidence,
    ),
    "buyer_remarks": Tool(
        "What buyers said about one product. Written by strangers",
        "survey:read_all",
        ProductArgs,
        _remarks,
        needs_remarks=True,
    ),
    "compare_quotes": Tool(
        "Open supplier offers for one product by estimated landed cost",
        "supplier:read_cost",
        ProductArgs,
        _quotes,
    ),
    "open_orders": Tool("Purchase orders that are not finished", "purchase:read_cost", Args, _orders),
    "list_shipments": Tool("Shipments on the way or not yet settled", "shipment:read_all", Args, _shipments),
    "shipment_costs": Tool(
        "Landed cost of one shipment and what is missing", "purchase:read_cost", ShipmentArgs, _landed
    ),
    "stock_levels": Tool("Stock on hand, reserved and available by product", "stock:read_all", Args, _stock),
    "low_stock": Tool("Products below their reorder level", "stock:read_all", Args, _low),
    "sales_summary": Tool(
        "Sales, gross profit if allowed, what customers owe, and the best-selling products",
        "sale:read",
        DaysArgs,
        _sales,
    ),
    "receivables": Tool("What customers owe and how late it is", "sale:read", Args, _receivables),
    "open_sales": Tool("Sales orders that are not finished", "sale:read", Args, _open_sales),
    "what_to_buy": Tool(
        "Products that run out before new goods could arrive, with a calculated quantity",
        "stock:read_all",
        Args,
        _buy,
    ),
    "finance_summary": Tool(
        "Profit, running costs, money in each account and debts, from the books",
        "accounting:read",
        DaysArgs,
        _finance,
    ),
    "payables": Tool(
        "What is owed to suppliers and others, the oldest first", "accounting:read", Args, _payables
    ),
}


@dataclass(frozen=True)
class Agent:
    name: str
    purpose: str
    tools: tuple[str, ...]


AGENTS: dict[str, Agent] = {
    a.name: a
    for a in (
        Agent(
            "market_intelligence",
            "You explain what field surveys say about products, prices and buyers.",
            ("find_products", "product_evidence", "buyer_remarks"),
        ),
        Agent(
            "supplier_comparison",
            "You compare supplier offers for a product.",
            ("find_products", "compare_quotes"),
        ),
        Agent(
            "business_assistant",
            "You help decide which products deserve attention.",
            ("find_products", "rank_opportunities", "product_evidence", "compare_quotes"),
        ),
        Agent(
            "import_planning",
            "You help to follow purchase orders, shipments and their landed cost.",
            ("open_orders", "list_shipments", "shipment_costs"),
        ),
        Agent(
            "inventory_planning",
            "You explain what is in stock and what may have to be ordered. You order nothing.",
            ("stock_levels", "low_stock", "what_to_buy", "open_orders"),
        ),
        Agent(
            "sales_assistant",
            "You explain sales, open orders and what customers owe. You sell, promise and change nothing.",
            ("sales_summary", "receivables", "open_sales", "stock_levels"),
        ),
        Agent(
            "finance_assistant",
            "You explain profit, costs, money and debts from the books. You pay, post, approve and file "
            "nothing, and you give no tax advice.",
            ("finance_summary", "payables", "receivables", "sales_summary"),
        ),
    )
}


def allowed(ctx: TenantContext, agent: Agent, *, share_remarks: bool) -> list[str]:
    """The agent's list, cut down to what this person may do now. Never wider than either."""
    return [
        n
        for n in agent.tools
        if ctx.grants.has_somewhere(TOOLS[n].permission) and (share_remarks or not TOOLS[n].needs_remarks)
    ]


def specs(names: list[str]) -> list[ToolSpec]:
    return [ToolSpec(n, TOOLS[n].description, schema(TOOLS[n].args)) for n in names]


def run(
    ctx: TenantContext, agent: Agent, book: Workbook, name: str, raw: Any, *, share_remarks: bool
) -> dict[str, Any]:
    """Run one call, or raise ToolDenied. `ctx` must have been resolved for this call."""
    if name not in allowed(ctx, agent, share_remarks=share_remarks):
        raise ToolDenied("tool_not_allowed")
    tool = TOOLS[name]
    try:
        args = tool.args.model_validate(raw)
    except ValidationError as exc:
        raise ToolDenied("invalid_arguments") from exc
    book.start()
    tool.run(ctx, book, args)
    return book.for_model()
