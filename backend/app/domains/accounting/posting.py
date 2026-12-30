"""Journal entries from the records of the other modules. docs/accounting.md lists what is posted for each.

The records stay the source. This reads what has no entry yet and adds one for each. It can run as often as
anybody likes: a record is posted once (unique key), and a failure here never stops a sale or a delivery.
Nothing here is decided by a person, and nothing here changes a record.

- One pass goes through `SOURCES` in order. A cancellation mirrors the entry it cancels, so
  originals come first.
- `posted_until` moves on after a complete pass. The next one looks back `OVERLAP` before it, for records of
  transactions that were still open. A record that cannot be posted yet holds it back and is in `waiting`.
- A record dated in a closed month is posted on the first open day.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, or_, select, tuple_

from app.core.errors import Conflict
from app.domains.accounting.models import (
    Account,
    AccountingSettings,
    CustomerRefund,
    Disbursement,
    Expense,
    FiscalPeriod,
    JournalEntry,
    JournalLine,
    ManualJournal,
)
from app.domains.catalogue import service as catalogue
from app.domains.imports.models import CostComponent, LandedCost, LandedCostLine, Shipment
from app.domains.inventory.models import StockBatch, StockMovement, Warehouse
from app.domains.purchasing.models import (
    PurchaseOrder,
    PurchaseOrderEvent,
    PurchaseOrderItem,
    Receipt,
    ReceiptItem,
    SupplierPayment,
)
from app.domains.sales.models import (
    CreditNote,
    CustomerPayment,
    Delivery,
    DeliveryItem,
    Invoice,
    InvoiceItem,
    PaymentAllocation,
    SalesOrder,
    SalesReturn,
    SalesReturnItem,
)
from app.security.authz import TenantContext

CENT, ZERO = Decimal("0.01"), Decimal(0)
OVERLAP = timedelta(hours=1)
BATCH = 1000


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


@dataclass(frozen=True)
class Line:
    account: UUID
    amount: Decimal  # Debit positive, credit negative
    branch_id: UUID | None = None
    order_id: UUID | None = None
    shipment_id: UUID | None = None
    currency: str | None = None
    foreign: Decimal | None = None


@dataclass
class Draft:
    id: UUID
    day: date
    number: str
    text: str
    lines: list[Line]
    created_by: UUID | None = None
    approved_by: UUID | None = None


@dataclass
class Blocked:
    """A record that cannot be posted yet, and since when it exists."""

    number: str
    problem: str
    at: datetime


@dataclass
class Book:
    ctx: TenantContext
    settings: AccountingSettings
    since: datetime
    roles: dict[str, UUID]
    open_from: date | None
    blocked: list[Blocked] = field(default_factory=list)
    factors: dict[UUID, Decimal] = field(default_factory=dict)
    cursors: dict[str, tuple[Any, UUID]] = field(default_factory=dict)
    more: bool = False

    @property
    def base(self) -> str:
        return self.ctx.tenant.base_currency

    def local(self, moment: datetime) -> date:
        return moment.astimezone(ZoneInfo(self.ctx.tenant.timezone)).date()

    def line(self, role: str, amount: Decimal, **tags: Any) -> Line:
        return Line(self.roles[role], money(amount), **tags)

    def new(self, kind: str, source_id: Any) -> Any:
        """Condition: the record has no entry of this kind."""
        return ~(
            select(JournalEntry.id)
            .where(
                JournalEntry.tenant_id == self.ctx.tenant_id,
                JournalEntry.source_kind == kind,
                JournalEntry.source_id == source_id,
            )
            .exists()
        )

    def rows(self, stmt: Any, model: Any, kind: str, moment: Any) -> list[Any]:
        """The next records of the tenant without an entry, the oldest first. `more` says whether to ask
        again."""
        limit = self.since.date() if moment.type.python_type is date else self.since
        stmt = stmt.where(model.tenant_id == self.ctx.tenant_id, moment >= limit, self.new(kind, model.id))
        if kind in self.cursors:  # Some records get no entry. They must not be found again and again
            stmt = stmt.where(tuple_(moment, model.id) > self.cursors[kind])
        stmt = stmt.add_columns(moment.label("cursor_at"), model.id.label("cursor_id"))
        found = self.ctx.db.execute(stmt.order_by(moment, model.id).limit(BATCH)).all()
        self.more = len(found) == BATCH
        if found:
            self.cursors[kind] = (found[-1].cursor_at, found[-1].cursor_id)
        return [tuple(x[:-2]) for x in found]

    def mirror(self, kind: str, *source_ids: UUID) -> list[Line]:
        found = self.ctx.db.execute(
            select(JournalLine)
            .join(
                JournalEntry,
                (JournalEntry.tenant_id == JournalLine.tenant_id) & (JournalEntry.id == JournalLine.entry_id),
            )
            .where(
                JournalLine.tenant_id == self.ctx.tenant_id,
                JournalEntry.source_kind == kind,
                JournalEntry.source_id.in_(source_ids),
            )
            .order_by(JournalLine.id)
        ).scalars()
        return [
            Line(
                x.account_id, x.credit - x.debit, x.branch_id, x.order_id, x.shipment_id, x.currency,
                None if x.foreign_amount is None else -x.foreign_amount,
            )
            for x in found
        ]  # fmt: skip

    def balance(self, role: str, *, kinds: Iterable[str] = (), **tags: UUID) -> tuple[Decimal, Decimal]:
        """Debit less credit of an account for an order or shipment, in base currency and in that of the
        order."""
        stmt = select(
            func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0),
            func.coalesce(func.sum(JournalLine.foreign_amount), 0),
        ).where(
            JournalLine.tenant_id == self.ctx.tenant_id,
            JournalLine.account_id == self.roles[role],
            *(getattr(JournalLine, name) == value for name, value in tags.items()),
        )
        if kinds:
            stmt = stmt.join(
                JournalEntry,
                (JournalEntry.tenant_id == JournalLine.tenant_id) & (JournalEntry.id == JournalLine.entry_id),
            ).where(JournalEntry.source_kind.in_(kinds))
        base, foreign = self.ctx.db.execute(stmt).one()
        return base, foreign

    def price_factor(self, order: PurchaseOrder) -> Decimal:
        """A discount on the whole order lowers every line in proportion, as in the cost of the stock."""
        if order.id not in self.factors:
            gross = self.ctx.db.execute(
                select(func.sum(PurchaseOrderItem.quantity * PurchaseOrderItem.unit_price)).where(
                    PurchaseOrderItem.tenant_id == self.ctx.tenant_id, PurchaseOrderItem.order_id == order.id
                )
            ).scalar_one()
            self.factors[order.id] = (gross - order.discount) / gross if gross else Decimal(1)
        return self.factors[order.id]

    def owed(self, item: ReceiptItem, line: PurchaseOrderItem, order: PurchaseOrder) -> Decimal:
        """What the accepted goods cost, in the currency of the order. Not rounded, like the cost of the
        stock."""
        accepted = item.received - item.rejected
        return accepted / line.units_per_pack * line.unit_price * self.price_factor(order)


# --- Purchases ------------------------------------------------------------------------------------------

OWED = ("goods_owed", "goods_void", "order_change")


def _received(book: Book) -> Any:
    return (
        select(ReceiptItem, Receipt, PurchaseOrderItem, PurchaseOrder)
        .join(Receipt, (Receipt.tenant_id == ReceiptItem.tenant_id) & (Receipt.id == ReceiptItem.receipt_id))
        .join(
            PurchaseOrderItem,
            (PurchaseOrderItem.tenant_id == ReceiptItem.tenant_id)
            & (PurchaseOrderItem.id == ReceiptItem.order_item_id),
        )
        .join(
            PurchaseOrder,
            (PurchaseOrder.tenant_id == Receipt.tenant_id) & (PurchaseOrder.id == Receipt.order_id),
        )
        .where(ReceiptItem.received > ReceiptItem.rejected)
    )


def goods_owed(book: Book) -> list[Draft]:
    """Accepted goods are owed to the supplier at the price of the order. Refused goods are not."""
    out = []
    for item, receipt, line, order in book.rows(
        _received(book), ReceiptItem, "goods_owed", Receipt.created_at
    ):
        amount = book.owed(item, line, order)
        rate = catalogue.rate_on(
            book.ctx.db, book.ctx.tenant_id, order.currency, book.base, receipt.received_on
        )
        if rate is None:
            if receipt.voided_at is None:
                book.blocked.append(Blocked(receipt.number, "exchange_rate_missing", receipt.created_at))
            continue
        tags = {"order_id": order.id, "shipment_id": receipt.shipment_id}
        base = money(amount * rate)
        lines = [
            book.line("purchases_clearing", base, **tags),
            book.line("supplier_payable", -base, **tags, currency=order.currency, foreign=-money(amount)),
        ]
        out.append(
            Draft(item.id, receipt.received_on, receipt.number, f"Goods accepted for {order.number}", lines)
        )
    return out


def _reprice(book: Book, order: PurchaseOrder) -> Decimal:
    """What the goods that are here cost at the price of the order now, less what the books say is owed
    for them.
    Goods whose own entry still waits for an exchange rate are left out."""
    now_ = ZERO
    for item, _, line, _ in book.ctx.db.execute(
        _received(book).where(
            ReceiptItem.tenant_id == book.ctx.tenant_id,
            Receipt.order_id == order.id,
            Receipt.voided_at.is_(None),
            ~book.new("goods_owed", ReceiptItem.id),
        )
    ):
        now_ += money(book.owed(item, line, order))
    return now_ + book.balance("supplier_payable", kinds=OWED, order_id=order.id)[1]


def goods_void(book: Book) -> list[Draft]:
    """The opposite of the entry for the goods, and of any change of their price since."""
    stmt = (
        select(Receipt, PurchaseOrder)
        .join(
            PurchaseOrder,
            (PurchaseOrder.tenant_id == Receipt.tenant_id) & (PurchaseOrder.id == Receipt.order_id),
        )
        .where(Receipt.voided_at.is_not(None))
    )
    out = []
    pending: dict[UUID, Decimal] = {}  # Of this pass, not written yet
    for r, order in book.rows(stmt, Receipt, "goods_void", Receipt.voided_at):
        items = book.ctx.db.execute(
            select(ReceiptItem.id).where(
                ReceiptItem.tenant_id == book.ctx.tenant_id, ReceiptItem.receipt_id == r.id
            )
        ).scalars()
        lines = book.mirror("goods_owed", *items)
        if not lines:
            continue
        day = book.local(r.voided_at)
        done = pending.get(order.id, ZERO) + sum((x.foreign or ZERO for x in lines), ZERO)
        if change := _reprice(book, order) + done:
            # At the rate of the entry that is taken back
            base = sum((x.amount for x in lines if x.foreign), ZERO)
            foreign = sum((x.foreign or ZERO for x in lines), ZERO)
            lines += _price_change(book, order, change, base / foreign)
            done -= change
        pending[order.id] = done
        out.append(Draft(r.id, day, r.number, "Receipt voided", lines))
    return out


def _price_change(book: Book, order: PurchaseOrder, difference: Decimal, rate: Decimal) -> list[Line]:
    base = money(difference * rate)
    return [
        book.line("purchase_differences", base, order_id=order.id),
        book.line("supplier_payable", -base, order_id=order.id, currency=order.currency, foreign=-difference),
    ]


def order_change(book: Book) -> list[Draft]:
    """An order that was approved again may cost something else for goods that are here already."""
    stmt = (
        select(PurchaseOrderEvent, PurchaseOrder)
        .join(
            PurchaseOrder,
            (PurchaseOrder.tenant_id == PurchaseOrderEvent.tenant_id)
            & (PurchaseOrder.id == PurchaseOrderEvent.order_id),
        )
        .where(PurchaseOrderEvent.kind == "approved", PurchaseOrderEvent.revision > 1)
    )
    out = []
    seen: set[UUID] = set()
    for event, order in book.rows(stmt, PurchaseOrderEvent, "order_change", PurchaseOrderEvent.created_at):
        if order.id in seen:  # The entry for the other approval in this pass covers it
            continue
        seen.add(order.id)
        if (difference := _reprice(book, order)) == 0:
            continue
        day = book.local(event.created_at)
        rate = catalogue.rate_on(book.ctx.db, book.ctx.tenant_id, order.currency, book.base, day)
        if rate is None:
            book.blocked.append(Blocked(order.number, "exchange_rate_missing", event.created_at))
            continue
        lines = _price_change(book, order, difference, rate)
        out.append(Draft(event.id, day, order.number, "Price of the order changed", lines))
    return out


def supplier_payment(book: Book) -> list[Draft]:
    stmt = select(SupplierPayment, PurchaseOrder).join(
        PurchaseOrder,
        (PurchaseOrder.tenant_id == SupplierPayment.tenant_id)
        & (PurchaseOrder.id == SupplierPayment.order_id),
    )
    names = {"deposit": "Deposit", "balance": "Payment", "refund": "Refund", "credit": "Credit note",
             "reversal": "Correction"}  # fmt: skip
    out = []
    for p, order in book.rows(stmt, SupplierPayment, "supplier_payment", SupplierPayment.created_at):
        origin = book.ctx.db.get_one(SupplierPayment, p.reverses_id) if p.reverses_id else p
        base = money(p.amount * p.exchange_rate)
        amount = money(p.amount)
        if origin.kind == "credit":
            other = book.line("purchase_differences", -base, order_id=order.id)
        else:
            other = Line(origin.money_account_id or book.roles["bank"], -base, order_id=order.id)
        lines = [
            book.line("supplier_payable", base, order_id=order.id, currency=order.currency, foreign=amount),
            other,
        ]
        text_ = f"{names[p.kind]}, supplier, {order.number}"
        out.append(
            Draft(p.id, p.paid_on, p.reference or order.number, text_, lines, created_by=p.recorded_by)
        )
    return out


def shipment_cost(book: Book) -> list[Draft]:
    """Real costs only. Tax that can be claimed back is not part of the cost of the goods."""
    stmt = (
        select(CostComponent, Shipment.number)
        .join(
            Shipment,
            (Shipment.tenant_id == CostComponent.tenant_id) & (Shipment.id == CostComponent.shipment_id),
        )
        .where(CostComponent.stage == "actual", CostComponent.base_amount > 0)
    )
    out = []
    for c, number in book.rows(stmt, CostComponent, "shipment_cost", CostComponent.created_at):
        tags = {"shipment_id": c.shipment_id}
        lines = [
            book.line("input_tax" if c.recoverable else "purchases_clearing", c.base_amount, **tags),
            book.line("other_payable", -c.base_amount, **tags, currency=c.currency, foreign=-c.amount),
        ]
        out.append(Draft(c.id, c.incurred_on, number, c.description, lines, created_by=c.created_by))
    return out


def shipment_cost_void(book: Book) -> list[Draft]:
    stmt = (
        select(CostComponent, Shipment.number)
        .join(
            Shipment,
            (Shipment.tenant_id == CostComponent.tenant_id) & (Shipment.id == CostComponent.shipment_id),
        )
        .where(CostComponent.stage == "actual", CostComponent.voided_at.is_not(None))
    )
    return [
        Draft(
            c.id,
            book.local(c.voided_at),
            number,
            f"Voided: {c.description}",
            book.mirror("shipment_cost", c.id),
        )
        for c, number in book.rows(stmt, CostComponent, "shipment_cost_void", CostComponent.voided_at)
    ]


def landed_cost(book: Book) -> list[Draft]:
    """After the stock was brought to its final cost, what remains between the goods, the bills and the
    stock is
    a loss that was written off, or a difference of exchange rates and rounding."""
    stmt = (
        select(LandedCost, Shipment.number, func.sum(LandedCostLine.written_off))
        .join(
            Shipment, (Shipment.tenant_id == LandedCost.tenant_id) & (Shipment.id == LandedCost.shipment_id)
        )
        .join(
            LandedCostLine,
            (LandedCostLine.tenant_id == LandedCost.tenant_id)
            & (LandedCostLine.landed_cost_id == LandedCost.id),
        )
        .where(LandedCost.status == "approved")  # The one in force settles for those before it
        .group_by(LandedCost.id, Shipment.number)
    )
    out = []
    for c, number, lost in book.rows(stmt, LandedCost, "landed_cost", LandedCost.decided_at):
        rest, _ = book.balance("purchases_clearing", shipment_id=c.shipment_id)
        loss = lost - book.balance("stock_losses", kinds=("landed_cost",), shipment_id=c.shipment_id)[0]
        tags = {"shipment_id": c.shipment_id}
        lines = [
            book.line("purchases_clearing", -rest, **tags),
            book.line("stock_losses", loss, **tags),
            book.line("purchase_differences", rest - loss, **tags),
        ]
        assert c.decided_at is not None  # noqa: S101  # nosec B101
        text_ = f"Landed cost {c.version} settled"
        out.append(Draft(c.id, book.local(c.decided_at), number, text_, lines, approved_by=c.decided_by))
    return out


# --- Stock ----------------------------------------------------------------------------------------------

# Where the other side of a change of the stock value goes: (cost of what left, origin of what came).
STOCK = {
    "receipt": ("cogs", "purchases_clearing", "Goods received"),
    "receipt_void": ("cogs", "purchases_clearing", "Receipt voided"),
    "revaluation": ("cogs", "purchases_clearing", "Cost of goods corrected"),
    "opening": ("opening", "opening", "Opening stock"),
    "sale": ("uninvoiced_goods", "uninvoiced_goods", "Goods sent to a customer"),
    "customer_return": ("uninvoiced_goods", "uninvoiced_goods", "Goods back from a customer"),
    "internal_use": ("own_use", "own_use", "Goods used by ourselves"),
    "supplier_return": ("purchase_differences", "purchase_differences", "Goods sent back to a supplier"),
    "damage": ("stock_losses", "stock_losses", "Damaged goods"),
    "loss": ("stock_losses", "stock_losses", "Lost goods"),
    "found": ("stock_losses", "stock_losses", "Found goods"),
    "count": ("stock_losses", "stock_losses", "Difference in a count"),
    "transfer_loss": ("stock_losses", "stock_losses", "Lost on the way"),
}


def stock(book: Book) -> list[Draft]:
    stmt = (
        select(StockMovement, Warehouse.branch_id, Receipt)
        .outerjoin(
            Warehouse,
            (Warehouse.tenant_id == StockMovement.tenant_id) & (Warehouse.id == StockMovement.warehouse_id),
        )
        .join(
            StockBatch,
            (StockBatch.tenant_id == StockMovement.tenant_id) & (StockBatch.id == StockMovement.batch_id),
        )
        .outerjoin(
            ReceiptItem,
            (ReceiptItem.tenant_id == StockBatch.tenant_id) & (ReceiptItem.id == StockBatch.receipt_item_id),
        )
        .outerjoin(
            Receipt, (Receipt.tenant_id == ReceiptItem.tenant_id) & (Receipt.id == ReceiptItem.receipt_id)
        )
        .where(or_(StockMovement.value != 0, StockMovement.expense != 0))
    )
    out = []
    for m, branch, receipt in book.rows(stmt, StockMovement, "stock", StockMovement.created_at):
        gone, origin, words = STOCK[m.kind]
        tags = {}
        if origin == "purchases_clearing" and receipt is not None:
            tags = {"order_id": receipt.order_id, "shipment_id": receipt.shipment_id}
        lines = [
            book.line("inventory", m.value, branch_id=branch),
            book.line(gone, m.expense, branch_id=branch),
            book.line(origin, -m.value - m.expense, branch_id=branch, **tags),
        ]
        day = receipt.received_on if m.kind == "receipt" and receipt is not None else book.local(m.created_at)
        out.append(Draft(m.id, day, m.reference_number, words, lines, created_by=m.created_by))
    return out


# --- Sales ----------------------------------------------------------------------------------------------


def invoice(book: Book) -> list[Draft]:
    cost = (
        select(func.sum(InvoiceItem.cost))
        .where(InvoiceItem.tenant_id == Invoice.tenant_id, InvoiceItem.invoice_id == Invoice.id)
        .correlate(Invoice)
        .scalar_subquery()
    )
    stmt = (
        select(Invoice, Warehouse.branch_id, cost)
        .join(SalesOrder, (SalesOrder.tenant_id == Invoice.tenant_id) & (SalesOrder.id == Invoice.order_id))
        .join(
            Warehouse,
            (Warehouse.tenant_id == SalesOrder.tenant_id) & (Warehouse.id == SalesOrder.warehouse_id),
        )
    )
    out = []
    for i, branch, goods in book.rows(stmt, Invoice, "invoice", Invoice.created_at):
        tags = {"branch_id": branch}
        lines = [
            book.line("receivable", i.total, **tags),
            book.line("sales", -i.net, **tags),
            book.line("output_tax", -i.tax, **tags),
            book.line("cogs", goods, **tags),
            book.line("uninvoiced_goods", -goods, **tags),
        ]
        out.append(Draft(i.id, i.issued_on, i.number, f"Invoice, {i.buyer.get('name', '')}"[:200], lines,
                         created_by=i.created_by))  # fmt: skip
    return out


def sales_return(book: Book) -> list[Draft]:
    """Goods that were invoiced and came back no longer count as sold."""
    stmt = (
        select(SalesReturnItem, SalesReturn, Warehouse.branch_id)
        .join(
            SalesReturn,
            (SalesReturn.tenant_id == SalesReturnItem.tenant_id)
            & (SalesReturn.id == SalesReturnItem.return_id),
        )
        .join(
            DeliveryItem,
            (DeliveryItem.tenant_id == SalesReturnItem.tenant_id)
            & (DeliveryItem.id == SalesReturnItem.delivery_item_id),
        )
        .join(
            Delivery,
            (Delivery.tenant_id == DeliveryItem.tenant_id) & (Delivery.id == DeliveryItem.delivery_id),
        )
        .join(
            Warehouse, (Warehouse.tenant_id == Delivery.tenant_id) & (Warehouse.id == Delivery.warehouse_id)
        )
        .where(SalesReturnItem.cost != SalesReturnItem.uninvoiced_cost)
    )
    out = []
    for item, r, branch in book.rows(stmt, SalesReturnItem, "sales_return", SalesReturn.created_at):
        cost = item.cost - item.uninvoiced_cost
        lines = [
            book.line("uninvoiced_goods", cost, branch_id=branch), book.line("cogs", -cost, branch_id=branch)
        ]  # fmt: skip
        out.append(Draft(item.id, book.local(r.created_at), r.number, "Sold goods came back", lines))
    return out


def credit_note(book: Book) -> list[Draft]:
    stmt = (
        select(CreditNote, Warehouse.branch_id)
        .join(Invoice, (Invoice.tenant_id == CreditNote.tenant_id) & (Invoice.id == CreditNote.invoice_id))
        .join(SalesOrder, (SalesOrder.tenant_id == Invoice.tenant_id) & (SalesOrder.id == Invoice.order_id))
        .join(
            Warehouse,
            (Warehouse.tenant_id == SalesOrder.tenant_id) & (Warehouse.id == SalesOrder.warehouse_id),
        )
        .where(CreditNote.status == "issued")
    )
    out = []
    for n, branch in book.rows(stmt, CreditNote, "credit_note", CreditNote.issued_on):
        tags = {"branch_id": branch}
        lines = [
            book.line("sales_credits", n.net, **tags),
            book.line("output_tax", n.tax, **tags),
            book.line("receivable", -n.total, **tags),
        ]
        out.append(Draft(n.id, n.issued_on, n.number, n.reason[:200], lines, n.created_by, n.decided_by))
    return out


def customer_payment(book: Book) -> list[Draft]:
    """All money of customers first counts as paid in advance. Using it for an invoice is a second entry."""
    out = []
    for (p,) in book.rows(
        select(CustomerPayment), CustomerPayment, "customer_payment", CustomerPayment.created_at
    ):
        account = p.money_account_id or book.roles[p.method]
        lines = [Line(account, p.amount), book.line("customer_deposits", -p.amount)]
        out.append(
            Draft(p.id, p.received_on, p.number, "Payment of a customer", lines, created_by=p.created_by)
        )
    return out


def customer_payment_reversal(book: Book) -> list[Draft]:
    stmt = select(CustomerPayment).where(CustomerPayment.reversed_at.is_not(None))
    return [
        Draft(
            p.id, book.local(p.reversed_at), p.number, "Payment of a customer reversed",
            book.mirror("customer_payment", p.id), created_by=p.reversed_by,
        )
        for (p,) in book.rows(stmt, CustomerPayment, "customer_payment_reversal", CustomerPayment.reversed_at)
    ]  # fmt: skip


def _allocations() -> Any:
    return (
        select(PaymentAllocation, CustomerPayment.number, Invoice.number)
        .join(
            CustomerPayment,
            (CustomerPayment.tenant_id == PaymentAllocation.tenant_id)
            & (CustomerPayment.id == PaymentAllocation.payment_id),
        )
        .join(
            Invoice,
            (Invoice.tenant_id == PaymentAllocation.tenant_id) & (Invoice.id == PaymentAllocation.invoice_id),
        )
    )


def allocation(book: Book) -> list[Draft]:
    return [
        Draft(
            a.id,
            book.local(a.created_at),
            number,
            f"Used for {to}",
            [book.line("customer_deposits", a.amount), book.line("receivable", -a.amount)],
        )
        for a, number, to in book.rows(
            _allocations(), PaymentAllocation, "allocation", PaymentAllocation.created_at
        )
    ]


def allocation_end(book: Book) -> list[Draft]:
    stmt = _allocations().where(PaymentAllocation.ended_at.is_not(None))
    return [
        Draft(
            a.id, book.local(a.ended_at), number, f"No longer used for {to}", book.mirror("allocation", a.id)
        )
        for a, number, to in book.rows(stmt, PaymentAllocation, "allocation_end", PaymentAllocation.ended_at)
    ]


def customer_refund(book: Book) -> list[Draft]:
    stmt = select(CustomerRefund).where(CustomerRefund.status == "approved")
    return [
        Draft(
            r.id,
            r.paid_on,
            r.number,
            "Paid back to a customer",
            [book.line("customer_deposits", r.amount), Line(r.money_account_id, -r.amount)],
            created_by=r.created_by,
            approved_by=r.decided_by,
        )
        for (r,) in book.rows(stmt, CustomerRefund, "customer_refund", CustomerRefund.decided_at)
    ]


# --- Entered in the books -------------------------------------------------------------------------------


def expense(book: Book) -> list[Draft]:
    stmt = select(Expense).where(Expense.status.in_(("approved", "voided")))
    out = []
    for (e,) in book.rows(stmt, Expense, "expense", Expense.decided_at):
        lines = [
            Line(e.account_id, e.net, branch_id=e.branch_id),
            book.line("input_tax", e.tax, branch_id=e.branch_id),
            book.line(
                "other_payable",
                -e.net - e.tax,
                branch_id=e.branch_id,
                currency=book.base,
                foreign=-e.net - e.tax,
            ),
        ]
        text_ = f"{e.payee}: {e.description}"[:200]
        out.append(Draft(e.id, e.expense_on, e.number, text_, lines, e.created_by, e.decided_by))
    return out


def expense_void(book: Book) -> list[Draft]:
    stmt = select(Expense).where(Expense.status == "voided")
    return [
        Draft(e.id, book.local(e.voided_at), e.number, f"Voided: {e.payee}", book.mirror("expense", e.id))
        for (e,) in book.rows(stmt, Expense, "expense_void", Expense.voided_at)
    ]


def disbursement(book: Book) -> list[Draft]:
    out = []
    for d, currency, shipment, branch in book.rows(
        select(
            Disbursement,
            func.coalesce(CostComponent.currency, book.base),
            CostComponent.shipment_id,
            Expense.branch_id,
        )
        .outerjoin(
            CostComponent,
            (CostComponent.tenant_id == Disbursement.tenant_id) & (CostComponent.id == Disbursement.cost_id),
        )
        .outerjoin(
            Expense, (Expense.tenant_id == Disbursement.tenant_id) & (Expense.id == Disbursement.expense_id)
        ),
        Disbursement,
        "disbursement",
        Disbursement.created_at,
    ):
        tags = {"shipment_id": shipment, "branch_id": branch}
        lines = [
            book.line("other_payable", d.settles, **tags, currency=currency, foreign=d.amount),
            Line(d.money_account_id, -d.base_amount, **tags),
            book.line("exchange_differences", d.base_amount - d.settles, **tags),
        ]
        out.append(
            Draft(
                d.id,
                d.paid_on,
                d.number,
                f"Paid, {d.reference}" if d.reference else "Paid",
                lines,
                created_by=d.created_by,
            )
        )
    return out


def disbursement_reversal(book: Book) -> list[Draft]:
    stmt = select(Disbursement).where(Disbursement.reversed_at.is_not(None))
    return [
        Draft(
            d.id,
            book.local(d.reversed_at),
            d.number,
            "Payment reversed",
            book.mirror("disbursement", d.id),
            created_by=d.reversed_by,
        )
        for (d,) in book.rows(stmt, Disbursement, "disbursement_reversal", Disbursement.reversed_at)
    ]


def manual(book: Book) -> list[Draft]:
    stmt = select(ManualJournal).where(ManualJournal.status == "approved")
    return [
        Draft(
            j.id,
            j.entry_on,
            j.number,
            j.description,
            [
                Line(
                    UUID(x["account_id"]),
                    Decimal(x["amount"]),
                    UUID(x["branch_id"]) if x.get("branch_id") else None,
                )
                for x in j.lines
            ],
            j.created_by,
            j.decided_by,
        )
        for (j,) in book.rows(stmt, ManualJournal, "manual", ManualJournal.decided_at)
    ]


SOURCES: tuple[tuple[str, Callable[[Book], list[Draft]]], ...] = (
    ("goods_owed", goods_owed),
    ("goods_void", goods_void),
    ("order_change", order_change),
    ("supplier_payment", supplier_payment),
    ("shipment_cost", shipment_cost),
    ("shipment_cost_void", shipment_cost_void),
    ("stock", stock),
    ("landed_cost", landed_cost),
    ("invoice", invoice),
    ("sales_return", sales_return),
    ("credit_note", credit_note),
    ("customer_payment", customer_payment),
    ("allocation", allocation),
    ("allocation_end", allocation_end),
    ("customer_payment_reversal", customer_payment_reversal),
    ("customer_refund", customer_refund),
    ("expense", expense),
    ("expense_void", expense_void),
    ("disbursement", disbursement),
    ("disbursement_reversal", disbursement_reversal),
    ("manual", manual),
)


# --- Writing --------------------------------------------------------------------------------------------


def lock_settings(ctx: TenantContext) -> AccountingSettings:
    """Held to the end of the transaction, so nothing is posted while a month is closed or by two at once."""
    row = ctx.db.execute(
        select(AccountingSettings)
        .where(AccountingSettings.tenant_id == ctx.tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None:
        raise Conflict("The books were not started yet", code="accounting_not_started")
    return row


def open_from(ctx: TenantContext) -> date | None:
    """The first day that can still be posted to. None while no month was closed."""
    last = ctx.db.execute(
        select(func.max(FiscalPeriod.month)).where(
            FiscalPeriod.tenant_id == ctx.tenant_id, FiscalPeriod.status == "closed"
        )
    ).scalar_one()
    return (last + timedelta(days=32)).replace(day=1) if last else None


def roles_of(ctx: TenantContext) -> dict[str, UUID]:
    rows = ctx.db.execute(
        select(Account.role, Account.id).where(Account.tenant_id == ctx.tenant_id, Account.role.is_not(None))
    )
    return {role: id_ for role, id_ in rows if role}


def write(book: Book, kind: str, drafts: Iterable[Draft]) -> int:
    entries, lines = [], []
    for d in drafts:
        kept = [x for x in d.lines if x.amount]
        if not kept:
            continue
        book.settings.last_entry += 1
        id_ = uuid4()
        day = max(d.day, book.open_from) if book.open_from else d.day
        entries.append({
            "id": id_, "tenant_id": book.ctx.tenant_id, "number": book.settings.last_entry, "posted_on": day,
            "source_date": d.day, "source_kind": kind, "source_id": d.id, "source_number": d.number,
            "description": d.text, "created_by": d.created_by, "approved_by": d.approved_by,
        })  # fmt: skip
        lines += [
            {
                "id": uuid4(), "tenant_id": book.ctx.tenant_id, "entry_id": id_, "account_id": x.account,
                "posted_on": day, "debit": max(x.amount, ZERO), "credit": max(-x.amount, ZERO),
                "branch_id": x.branch_id, "order_id": x.order_id, "shipment_id": x.shipment_id,
                "currency": x.currency, "foreign_amount": x.foreign,
            }
            for x in kept
        ]  # fmt: skip
    if entries:
        book.ctx.db.execute(insert(JournalEntry), entries)
        book.ctx.db.execute(insert(JournalLine), lines)
        book.ctx.db.flush()
    return len(entries)


def _exchange(book: Book) -> int:
    """Orders that are paid in their own currency, but not in ours: the rest is the change of the rate."""
    line = JournalLine
    rows = book.ctx.db.execute(
        select(
            line.order_id, PurchaseOrder.number, func.sum(line.debit - line.credit), func.max(line.posted_on)
        )
        .join(
            PurchaseOrder, (PurchaseOrder.tenant_id == line.tenant_id) & (PurchaseOrder.id == line.order_id)
        )
        .where(
            line.tenant_id == book.ctx.tenant_id,
            line.account_id == book.roles["supplier_payable"],
            PurchaseOrder.currency != book.base,
        )
        .group_by(line.order_id, PurchaseOrder.number)
        .having(func.sum(line.foreign_amount) == 0, func.sum(line.debit - line.credit) != 0)
    ).all()
    return write(
        book,
        "exchange",
        [
            Draft(
                uuid4(),
                day,
                number,
                "Exchange difference of a paid order",
                [
                    book.line("supplier_payable", -rest, order_id=order_id),
                    book.line("exchange_differences", rest, order_id=order_id),
                ],
            )
            for order_id, number, rest, day in rows
        ],
    )


def post_new(ctx: TenantContext, *, limit: int = 4 * BATCH) -> bool:
    """One pass, or a part of a large one. True once nothing is left."""
    started = datetime.now(UTC)
    settings = lock_settings(ctx)
    since = settings.posted_until - OVERLAP if settings.posted_until else datetime(1970, 1, 2, tzinfo=UTC)
    book = Book(ctx, settings, since, roles_of(ctx), open_from(ctx))
    written = 0
    for kind, source in SOURCES:
        while True:
            written += write(book, kind, source(book))
            if not book.more:
                break
            if written >= limit:
                ctx.db.flush()
                return False
    _exchange(book)
    settings.posted_until = min([started, *(b.at for b in book.blocked)])
    settings.waiting = [{"number": b.number, "problem": b.problem} for b in book.blocked[:50]]
    ctx.db.flush()
    return True


def post_all(ctx: TenantContext) -> None:
    while not post_new(ctx):
        pass
