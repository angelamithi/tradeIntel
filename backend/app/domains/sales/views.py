"""What the API shows. Costs and margins only to those who may see the value of the stock."""

from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import case, select
from sqlalchemy.orm import aliased

from app.core.errors import NotFound
from app.domains.catalogue.models import Variant
from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.identity.models import User
from app.domains.inventory import service as inventory
from app.domains.inventory.models import Bin, StockBatch, StockItem, Warehouse
from app.domains.inventory.reports import sees_value
from app.domains.sales import billing, deliveries, orders, settings
from app.domains.sales.common import ZERO, Progress, names, order_items, progress, value_of
from app.domains.sales.models import (
    CreditNote,
    CreditNoteItem,
    CustomerPayment,
    Delivery,
    DeliveryItem,
    Invoice,
    InvoiceItem,
    PaymentAllocation,
    Price,
    Quotation,
    QuotationItem,
    SalesOrder,
    SalesOrderItem,
    SalesReturn,
    SalesReturnItem,
)
from app.domains.sales.pricing import Amount, line, money
from app.domains.sales.schemas import (
    AccountOut,
    CreditNoteRow,
    CustomerPaymentOut,
    DeliveryItemOut,
    DeliveryOut,
    DeliveryRow,
    InvoiceLineOut,
    InvoiceOut,
    InvoicePreview,
    InvoiceRow,
    LinkOut,
    PickLine,
    PickOut,
    PriceOut,
    QuotationOut,
    QuotationRow,
    ReturnOut,
    SalesOrderLineOut,
    SalesOrderOut,
    SalesOrderRow,
    SettledOut,
)
from app.domains.sourcing.service import today
from app.security.authz import TenantContext


def plain(value: Decimal) -> str:
    return f"{value.normalize():f}"


def person(ctx: TenantContext, user_id: UUID | None) -> str | None:
    return ctx.db.execute(select(User.full_name).where(User.id == user_id)).scalar() if user_id else None


def with_customer(ctx: TenantContext, model: Any, *more: Any) -> Any:
    """Rows of a document with the name of its customer, for customers the person may see."""
    return (
        select(model, Customer.name, *more)
        .join(Customer, (Customer.tenant_id == model.tenant_id) & (Customer.id == model.customer_id))
        .where(model.tenant_id == ctx.tenant_id, customers.visible(ctx))
    )


def unit_costs(ctx: TenantContext, variant_ids: Any) -> dict[UUID, Decimal]:
    rows = ctx.db.execute(
        select(StockItem.variant_id, StockItem.value, StockItem.quantity).where(
            StockItem.tenant_id == ctx.tenant_id,
            StockItem.variant_id.in_(variant_ids),
            StockItem.quantity > 0,
        )
    )
    return {v: value / quantity for v, value, quantity in rows}


def _line(
    i: QuotationItem | SalesOrderItem, label: dict[UUID, tuple[str, str, str]], amount: Amount
) -> dict[str, Any]:
    name, unit, sku = label[i.variant_id]
    return {
        "id": i.id, "variant_id": i.variant_id, "product": name, "sku": sku, "base_unit_code": unit,
        "unit_code": i.unit_code, "units_per_pack": i.units_per_pack, "quantity": i.quantity,
        "unit_price": i.unit_price, "list_price": i.list_price, "discount_percent": i.discount_percent,
        "tax_code": i.tax_code, "tax_percent": i.tax_percent, "net": amount.net, "tax": amount.tax,
        "total": amount.total,
    }  # fmt: skip


# --- Prices and terms -----------------------------------------------------------------------------------


def price_rows(ctx: TenantContext, list_id: UUID, q: str | None) -> list[PriceOut]:
    """Prices of today and what is planned next. At most 500."""
    price_list, day = settings.get_list(ctx, list_id), today(ctx)
    now_ = settings.prices(ctx, list_id, day)
    coming: dict[settings.PriceKey, Price] = {}
    for p in ctx.db.execute(
        select(Price)
        .where(Price.tenant_id == ctx.tenant_id, Price.price_list_id == list_id, Price.effective_from > day)
        .order_by(Price.effective_from.desc(), Price.created_at)
    ).scalars():
        coming[p.variant_id, p.unit_code] = p
    label = names(ctx, {v for v, _ in now_} | {v for v, _ in coming})
    costs = unit_costs(ctx, list(label)) if sees_value(ctx) else {}
    codes = settings.product_codes(ctx, list(label))
    s = settings.get_settings(ctx)
    rates = settings.rates(ctx, day) if s.charges_tax else {}
    out = []
    for key in sorted(now_.keys() | coming.keys(), key=lambda k: (label[k[0]][0].lower(), k[1])):
        name, unit, sku = label[key[0]]
        if q and q.lower() not in f"{name} {sku}".lower():
            continue
        current, n = now_.get(key), coming.get(key)
        any_ = current or n
        assert any_ is not None  # noqa: S101  # nosec B101
        cost = costs.get(key[0])
        unit_cost = money(cost * any_.units_per_pack) if cost is not None else None
        margin = None
        if current and current.price and unit_cost is not None:
            percent = rates.get(codes.get(key[0]) or s.default_tax_code or "", ZERO)
            net = current.price / (1 + percent / 100) if price_list.includes_tax else current.price
            margin = round((net - unit_cost) / net * 100, 1)
        out.append(
            PriceOut(
                variant_id=key[0], product=name, sku=sku, base_unit_code=unit, unit_code=key[1],
                units_per_pack=any_.units_per_pack, price=current.price if current else None,
                effective_from=any_.effective_from, next_price=n.price if n else None,
                next_from=n.effective_from if n else None, tax_code=codes.get(key[0]), unit_cost=unit_cost,
                margin_percent=margin,
            )
        )  # fmt: skip
        if len(out) == 500:
            break
    return out


def account(ctx: TenantContext, customer_id: UUID) -> AccountOut:
    customer = customers.get_customer(ctx, customer_id)
    terms, p, price_list = (
        settings.get_terms(ctx, customer_id),
        orders.position(ctx, customer_id),
        settings.list_for(ctx, customer_id),
    )
    return AccountOut(
        customer_id=customer_id,
        customer_name=customer.name,
        terms=terms,
        price_list_name=price_list.name if price_list else None,
        open_invoices=p.open_invoices,
        overdue=p.overdue,
        unallocated=p.unallocated,
        balance=p.open_invoices - p.unallocated,
        uninvoiced=p.uninvoiced,
        undelivered=p.undelivered,
        credit_left=p.limit - p.owed - p.undelivered,
    )


# --- Quotations and orders ------------------------------------------------------------------------------


def quotations(ctx: TenantContext) -> Any:
    return with_customer(ctx, Quotation, User.full_name).join(User, User.id == Quotation.created_by)


def quotation_row(ctx: TenantContext, row: Any) -> QuotationRow:
    return QuotationRow(**_quotation(ctx, row))


def _quotation(ctx: TenantContext, row: Any) -> dict[str, Any]:
    q, customer, author = row
    return {
        "id": q.id,
        "number": q.number,
        "customer_id": q.customer_id,
        "customer_name": customer,
        "status": q.status,
        "is_expired": q.status in ("draft", "sent") and q.valid_until < today(ctx),
        "valid_until": q.valid_until,
        "created_at": q.created_at,
        "created_by_name": author,
    }


def quotation_out(ctx: TenantContext, quotation_id: UUID) -> QuotationOut:
    row = ctx.db.execute(
        quotations(ctx).where(Quotation.id == quotation_id).execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise NotFound("Quotation not found", code="quotation_not_found")
    q: Quotation = row[0]
    items = orders.quotation_items(ctx, q.id)
    label = names(ctx, (i.variant_id for i in items))
    amounts = [
        line(i.quantity, i.unit_price, i.discount_percent, i.tax_percent, includes_tax=q.includes_tax)
        for i in items
    ]
    total = sum(amounts, Amount())
    order = ctx.db.execute(
        select(SalesOrder.id, SalesOrder.number).where(
            SalesOrder.tenant_id == ctx.tenant_id, SalesOrder.quotation_id == q.id
        )
    ).one_or_none()
    return QuotationOut(
        **_quotation(ctx, row), includes_tax=q.includes_tax, note=q.note, close_reason=q.close_reason,
        version=q.version, currency=ctx.tenant.base_currency, net=total.net, tax=total.tax, total=total.total,
        items=[_line(i, label, a) for i, a in zip(items, amounts, strict=True)],
        order_id=order[0] if order else None, order_number=order[1] if order else None,
    )  # fmt: skip


def sales_orders(ctx: TenantContext) -> Any:
    return (
        with_customer(ctx, SalesOrder, Warehouse.name, User.full_name)
        .join(User, User.id == SalesOrder.created_by)
        .join(
            Warehouse,
            (Warehouse.tenant_id == SalesOrder.tenant_id) & (Warehouse.id == SalesOrder.warehouse_id),
        )
    )


def order_row(row: Any) -> SalesOrderRow:
    return SalesOrderRow(**_order(row))


def _order(row: Any) -> dict[str, Any]:
    o, customer, warehouse, author = row
    return {
        "id": o.id, "number": o.number, "customer_id": o.customer_id, "customer_name": customer,
        "warehouse_id": o.warehouse_id, "warehouse_name": warehouse, "status": o.status,
        "created_at": o.created_at, "created_by_name": author,
    }  # fmt: skip


def order_out(ctx: TenantContext, order_id: UUID) -> SalesOrderOut:
    row = ctx.db.execute(
        sales_orders(ctx).where(SalesOrder.id == order_id).execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise NotFound("Order not found", code="sales_order_not_found")
    o: SalesOrder = row[0]
    items = order_items(ctx, [o.id])
    label, done = names(ctx, (i.variant_id for i in items)), progress(ctx, [o], items)
    amounts = {i.id: value_of(o, i, i.quantity * i.units_per_pack) for i in items}
    total = sum(amounts.values(), Amount())
    margin = None
    if sees_value(ctx):
        costs = unit_costs(ctx, [i.variant_id for i in items])
        if all(i.variant_id in costs for i in items):
            margin = total.net - money(
                sum((costs[i.variant_id] * i.quantity * i.units_per_pack for i in items), ZERO)
            )
    found = o.reasons
    if o.status == "submitted":  # As it is now, not as it was when it was submitted
        with ctx.db.no_autoflush:
            found = orders.reasons(ctx, o)[0]
            for i in items:
                ctx.db.expire(i)
    other = ctx.grants.has("sale:approve") and ctx.user_id not in (o.created_by, o.changed_by)
    hold = settings.get_terms(ctx, o.customer_id).on_hold and "on_hold" not in o.reasons
    quote = ctx.db.execute(
        select(Quotation.number).where(Quotation.tenant_id == ctx.tenant_id, Quotation.id == o.quotation_id)
    ).scalar()

    def links(model: Any, status: Any) -> list[LinkOut]:
        rows = ctx.db.execute(
            select(model.id, model.number, status)
            .where(model.tenant_id == ctx.tenant_id, model.order_id == o.id)
            .order_by(model.created_at, model.id)
        )
        return [LinkOut(id=i, number=n, status=str(s)) for i, n, s in rows]

    settled = case((Invoice.paid + Invoice.credited < Invoice.total, "open"), else_="settled")
    return SalesOrderOut(
        **_order(row),
        quotation_id=o.quotation_id,
        quotation_number=quote,
        includes_tax=o.includes_tax,
        payment_days=o.payment_days,
        customer_reference=o.customer_reference,
        deliver_to=o.deliver_to,
        note=o.note,
        reasons=found,
        credit_released=o.credit_released,
        closed_short=o.closed_short,
        decided_by_name=person(ctx, o.decided_by),
        decision_note=o.decision_note,
        version=o.version,
        currency=ctx.tenant.base_currency,
        net=total.net,
        tax=total.tax,
        total=total.total,
        expected_margin=margin,
        can_approve=o.status == "submitted" and other,
        can_release=o.status == "confirmed" and other and (not o.credit_released or hold),
        items=[_order_line(i, label, amounts[i.id], done[i.id]) for i in items],
        deliveries=links(Delivery, Delivery.status),
        invoices=links(Invoice, settled),
    )


def _order_line(
    i: SalesOrderItem, label: dict[UUID, tuple[str, str, str]], amount: Amount, p: Progress
) -> SalesOrderLineOut:
    return SalesOrderLineOut(
        **_line(i, label, amount),
        ordered=p.ordered,
        reserved=p.reserved,
        picking=p.picking,
        delivered=p.delivered,
        returned=p.returned,
        missing=p.missing,
        invoiced=p.invoiced,
        to_invoice=p.to_invoice,
        to_credit=p.to_credit,
    )


# --- Warehouse ------------------------------------------------------------------------------------------


def to_pick(ctx: TenantContext) -> list[PickOut]:
    """Confirmed orders with goods to pick or missing, the oldest first. At most 200."""
    rows = ctx.db.execute(
        select(SalesOrder, Customer.name, Warehouse.name)
        .join(
            Customer, (Customer.tenant_id == SalesOrder.tenant_id) & (Customer.id == SalesOrder.customer_id)
        )
        .join(
            Warehouse,
            (Warehouse.tenant_id == SalesOrder.tenant_id) & (Warehouse.id == SalesOrder.warehouse_id),
        )
        .where(
            SalesOrder.tenant_id == ctx.tenant_id,
            SalesOrder.status == "confirmed",
            SalesOrder.closed_short.is_(False),
            SalesOrder.warehouse_id.in_(inventory.warehouse_ids(ctx, "delivery:manage")),
        )
        .order_by(SalesOrder.confirmed_at, SalesOrder.id)
        .limit(200)
    ).all()
    items = order_items(ctx, [o.id for o, _, _ in rows])
    done, label = progress(ctx, [o for o, _, _ in rows], items), names(ctx, (i.variant_id for i in items))
    lines: dict[UUID, list[PickLine]] = {}
    for i in items:
        p, (name, unit, sku) = done[i.id], label[i.variant_id]
        if p.reserved or p.missing:
            lines.setdefault(i.order_id, []).append(
                PickLine(
                    order_item_id=i.id,
                    product=name,
                    sku=sku,
                    base_unit_code=unit,
                    reserved=p.reserved,
                    missing=p.missing,
                )
            )
    return [
        PickOut(
            order_id=o.id,
            order_number=o.number,
            customer_name=customer,
            deliver_to=o.deliver_to,
            warehouse_id=o.warehouse_id,
            warehouse_name=warehouse,
            confirmed_at=o.confirmed_at,
            lines=lines[o.id],
        )
        for o, customer, warehouse in rows
        if o.id in lines
    ]


def delivery_rows(ctx: TenantContext) -> Any:
    return (
        select(Delivery, SalesOrder, Customer.name, Warehouse.name)
        .join(SalesOrder, (SalesOrder.tenant_id == Delivery.tenant_id) & (SalesOrder.id == Delivery.order_id))
        .join(
            Customer, (Customer.tenant_id == SalesOrder.tenant_id) & (Customer.id == SalesOrder.customer_id)
        )
        .join(
            Warehouse, (Warehouse.tenant_id == Delivery.tenant_id) & (Warehouse.id == Delivery.warehouse_id)
        )
        .where(deliveries.visible(ctx))
    )


def _delivery(row: Any) -> dict[str, Any]:
    d, o, customer, warehouse = row
    return {
        "id": d.id, "number": d.number, "order_id": o.id, "order_number": o.number, "customer_name": customer,
        "warehouse_id": d.warehouse_id, "warehouse_name": warehouse, "status": d.status, "created_at":
        d.created_at,
        "dispatched_at": d.dispatched_at,
    }  # fmt: skip


def delivery_row(row: Any) -> DeliveryRow:
    return DeliveryRow(**_delivery(row))


def delivery_out(ctx: TenantContext, delivery_id: UUID) -> DeliveryOut:
    row = ctx.db.execute(
        delivery_rows(ctx).where(Delivery.id == delivery_id).execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise NotFound("Delivery not found", code="delivery_not_found")
    d, o = row[0], row[1]
    t = ctx.tenant_id
    items = ctx.db.execute(
        select(DeliveryItem, SalesOrderItem.variant_id, StockBatch.number, Bin.code)
        .join(
            SalesOrderItem,
            (SalesOrderItem.tenant_id == DeliveryItem.tenant_id)
            & (SalesOrderItem.id == DeliveryItem.order_item_id),
        )
        .join(
            StockBatch,
            (StockBatch.tenant_id == DeliveryItem.tenant_id) & (StockBatch.id == DeliveryItem.batch_id),
        )
        .join(Bin, (Bin.tenant_id == DeliveryItem.tenant_id) & (Bin.id == DeliveryItem.bin_id))
        .where(DeliveryItem.tenant_id == t, DeliveryItem.delivery_id == d.id)
        .order_by(SalesOrderItem.position, StockBatch.number, Bin.code)
    ).all()
    label = names(ctx, (v for _, v, _, _ in items))
    product = {i.id: label[v] for i, v, _, _ in items}
    returned: dict[UUID, list[str]] = {}
    for return_id, item_id, quantity in ctx.db.execute(
        select(SalesReturnItem.return_id, SalesReturnItem.delivery_item_id, SalesReturnItem.quantity)
        .where(SalesReturnItem.tenant_id == t, SalesReturnItem.delivery_item_id.in_(product))
        .order_by(SalesReturnItem.id)
    ):
        name, unit, _ = product[item_id]
        returned.setdefault(return_id, []).append(f"{plain(quantity)} {unit}: {name}")
    returns = ctx.db.execute(
        select(SalesReturn, User.full_name)
        .join(User, User.id == SalesReturn.created_by)
        .where(SalesReturn.tenant_id == t, SalesReturn.delivery_id == d.id)
        .order_by(SalesReturn.created_at, SalesReturn.id)
    )
    return DeliveryOut(
        **_delivery(row), deliver_to=o.deliver_to, customer_reference=o.customer_reference,
        created_by_name=person(ctx, d.created_by) or "", packed_by_name=person(ctx, d.packed_by),
        dispatched_by_name=person(ctx, d.dispatched_by), carrier=d.carrier, delivered_on=d.delivered_on,
        received_by_name=None if ctx.support else d.received_by_name,
        delivery_note=d.delivery_note, cancel_reason=d.cancel_reason,
        can_manage=ctx.grants.has("delivery:manage", deliveries.branch_of(ctx, d.warehouse_id)),
        items=[
            DeliveryItemOut(
                id=i.id, order_item_id=i.order_item_id, variant_id=v, product=label[v][0], sku=label[v][2],
                base_unit_code=label[v][1], batch_number=batch, bin_code=bin_, quantity=i.quantity,
                returned=i.returned,
            )
            for i, v, batch, bin_ in items
        ],
        returns=[
            ReturnOut(
                id=r.id, number=r.number, reason=r.reason, created_by_name=name, created_at=r.created_at,
                lines=returned.get(r.id, []),
            )
            for r, name in returns
        ],
    )  # fmt: skip


# --- Invoices, credit notes and payments ----------------------------------------------------------------


def preview(ctx: TenantContext, order_id: UUID) -> InvoicePreview:
    order: SalesOrder | None = ctx.db.execute(
        sales_orders(ctx).where(SalesOrder.id == order_id)
    ).scalar_one_or_none()
    if order is None:
        raise NotFound("Order not found", code="sales_order_not_found")
    new = billing.draft(ctx, order)
    label = names(ctx, (x[0].variant_id for x in new.lines))
    return InvoicePreview(
        currency=ctx.tenant.base_currency,
        includes_tax=order.includes_tax,
        due_on=new.due_on,
        net=new.amount.net,
        tax=new.amount.tax,
        total=new.amount.total,
        items=[
            InvoiceLineOut(
                id=None,
                variant_id=i.variant_id,
                description=label[i.variant_id][0],
                unit_code=i.unit_code,
                units_per_pack=i.units_per_pack,
                quantity=round(units / i.units_per_pack, 6),
                unit_price=i.unit_price,
                discount_percent=i.discount_percent,
                tax_code=code,
                tax_percent=percent,
                net=amount.net,
                tax=amount.tax,
                total=amount.total,
                credited=ZERO,
                base_quantity=units,
                base_quantity_credited=ZERO,
            )
            for i, units, code, percent, amount, _ in new.lines
        ],
    )


def invoices(ctx: TenantContext) -> Any:
    return with_customer(ctx, Invoice)


def _invoice(ctx: TenantContext, row: Any) -> dict[str, Any]:
    i, customer = row
    open_ = i.total - i.paid - i.credited
    return {
        "id": i.id,
        "number": i.number,
        "order_id": i.order_id,
        "customer_id": i.customer_id,
        "customer_name": customer,
        "issued_on": i.issued_on,
        "due_on": i.due_on,
        "currency": i.currency,
        "total": i.total,
        "open": open_,
        "is_overdue": open_ > 0 and i.due_on < today(ctx),
        "fiscal_reference": i.fiscal_reference,
        "created_at": i.created_at,
    }


def invoice_row(ctx: TenantContext, row: Any) -> InvoiceRow:
    return InvoiceRow(**_invoice(ctx, row))


def invoice_lines(ctx: TenantContext, items: Sequence[InvoiceItem]) -> list[InvoiceLineOut]:
    left = billing.left_of(ctx, items)
    return [
        InvoiceLineOut(
            id=i.id, variant_id=i.variant_id, description=i.description, unit_code=i.unit_code,
            units_per_pack=i.units_per_pack, quantity=round(i.quantity / i.units_per_pack, 6),
            unit_price=i.unit_price, discount_percent=i.discount_percent, tax_code=i.tax_code,
            tax_percent=i.tax_percent, net=i.net, tax=i.tax, total=i.net + i.tax,
            credited=i.net + i.tax - left[i.id].amount.total, base_quantity=i.quantity,
            base_quantity_credited=i.quantity - left[i.id].quantity,
        )
        for i in items
    ]  # fmt: skip


def invoice_out(ctx: TenantContext, invoice_id: UUID) -> InvoiceOut:
    invoice = billing.get_invoice(ctx, invoice_id)
    row = ctx.db.execute(invoices(ctx).where(Invoice.id == invoice_id)).one()
    items = billing.invoice_items(ctx, invoice.id)
    order = ctx.db.execute(
        select(SalesOrder.number).where(
            SalesOrder.tenant_id == ctx.tenant_id, SalesOrder.id == invoice.order_id
        )
    ).scalar_one()
    paid = ctx.db.execute(
        select(PaymentAllocation.amount, CustomerPayment)
        .join(
            CustomerPayment,
            (CustomerPayment.tenant_id == PaymentAllocation.tenant_id)
            & (CustomerPayment.id == PaymentAllocation.payment_id),
        )
        .where(
            PaymentAllocation.tenant_id == ctx.tenant_id,
            PaymentAllocation.invoice_id == invoice.id,
            PaymentAllocation.ended_at.is_(None),
        )
        .order_by(PaymentAllocation.created_at, PaymentAllocation.id)
    )
    notes = ctx.db.execute(
        credit_notes(ctx)
        .where(CreditNote.invoice_id == invoice.id)
        .order_by(CreditNote.created_at, CreditNote.id)
    ).all()
    return InvoiceOut(
        **_invoice(ctx, row), order_number=order, net=invoice.net, tax=invoice.tax, paid=invoice.paid,
        credited=invoice.credited, includes_tax=invoice.includes_tax,
        cost=sum((i.cost for i in items), ZERO) if sees_value(ctx) else None, items=invoice_lines(ctx, items),
        credit_notes=[credit_row(ctx, n) for n in notes],
        payments=[
            SettledOut(payment_id=p.id, number=p.number, received_on=p.received_on, amount=amount)
            for amount, p in paid
        ],
    )  # fmt: skip


def credit_notes(ctx: TenantContext) -> Any:
    author = aliased(User)
    return (
        with_customer(ctx, CreditNote, Invoice.number, Invoice.currency, author.full_name)
        .join(Invoice, (Invoice.tenant_id == CreditNote.tenant_id) & (Invoice.id == CreditNote.invoice_id))
        .join(author, author.id == CreditNote.created_by)
    )


def credit_lines(ctx: TenantContext, note_id: UUID) -> list[Any]:
    """(credit note line, invoice line, base unit)"""
    return list(
        ctx.db.execute(
            select(CreditNoteItem, InvoiceItem, Variant.base_unit_code)
            .join(
                InvoiceItem,
                (InvoiceItem.tenant_id == CreditNoteItem.tenant_id)
                & (InvoiceItem.id == CreditNoteItem.invoice_item_id),
            )
            .join(
                Variant, (Variant.tenant_id == InvoiceItem.tenant_id) & (Variant.id == InvoiceItem.variant_id)
            )
            .where(CreditNoteItem.tenant_id == ctx.tenant_id, CreditNoteItem.credit_note_id == note_id)
            .order_by(InvoiceItem.position)
        ).all()
    )


def credit_row(ctx: TenantContext, row: Any) -> CreditNoteRow:
    n, customer, invoice, currency, author = row
    return CreditNoteRow(
        id=n.id, number=n.number, invoice_id=n.invoice_id, invoice_number=invoice, customer_id=n.customer_id,
        customer_name=customer, status=n.status, reason=n.reason, currency=currency, net=n.net, tax=n.tax,
        total=n.total, issued_on=n.issued_on, fiscal_reference=n.fiscal_reference, created_by_name=author,
        created_at=n.created_at, decision_note=n.decision_note,
        can_decide=n.status == "submitted"
        and ctx.grants.has("credit_note:approve")
        and n.created_by != ctx.user_id,
        lines=[
            f"{plain(c.quantity)} {unit}: {i.description}" if c.quantity else f"Price: {i.description}"
            for c, i, unit in credit_lines(ctx, n.id)
        ],
    )  # fmt: skip


def credit_out(ctx: TenantContext, note_id: UUID) -> CreditNoteRow:
    billing.get_credit_note(ctx, note_id)  # Fresh from the database, or not found
    return credit_row(ctx, ctx.db.execute(credit_notes(ctx).where(CreditNote.id == note_id)).one())


def payments(ctx: TenantContext) -> Any:
    return with_customer(ctx, CustomerPayment, User.full_name).join(
        User, User.id == CustomerPayment.created_by
    )


def payment_row(ctx: TenantContext, row: Any) -> CustomerPaymentOut:
    p, customer, author = row
    settled = ctx.db.execute(
        select(Invoice.number)
        .join(
            PaymentAllocation,
            (PaymentAllocation.tenant_id == Invoice.tenant_id) & (PaymentAllocation.invoice_id == Invoice.id),
        )
        .where(
            Invoice.tenant_id == ctx.tenant_id,
            PaymentAllocation.payment_id == p.id,
            PaymentAllocation.ended_at.is_(None),
        )
        .order_by(Invoice.number)
        .distinct()
    ).scalars()
    return CustomerPaymentOut(
        id=p.id,
        number=p.number,
        customer_id=p.customer_id,
        customer_name=customer,
        currency=ctx.tenant.base_currency,
        amount=p.amount,
        unallocated=ZERO if p.reversed_at else p.amount - p.allocated - p.refunded,
        refunded=p.refunded,
        method=p.method,
        reference=p.reference,
        received_on=p.received_on,
        note=p.note,
        created_by_name=author,
        created_at=p.created_at,
        reversed_at=p.reversed_at,
        reversal_reason=p.reversal_reason,
        invoices=list(settled),
    )


def payment_out(ctx: TenantContext, payment_id: UUID) -> CustomerPaymentOut:
    billing.get_payment(ctx, payment_id)
    return payment_row(ctx, ctx.db.execute(payments(ctx).where(CustomerPayment.id == payment_id)).one())
