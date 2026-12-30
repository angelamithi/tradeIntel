from datetime import timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select

from app.domains.customers import service as customers
from app.domains.customers.models import Customer
from app.domains.inventory.reports import sees_value
from app.domains.sales.models import (
    CreditNote,
    CustomerPayment,
    Delivery,
    DeliveryItem,
    Invoice,
    InvoiceItem,
    SalesOrder,
    SalesReturn,
    SalesReturnItem,
)
from app.domains.sourcing.service import today
from app.security.authz import TenantContext


class SalesPart(BaseModel):
    """For the customers the person may see. The first four are of the chosen days, the others as of now."""

    own_only: bool
    net_sales: Decimal  # Invoices less credit notes, without tax
    invoices: int
    gross_profit: Decimal | None  # Null without the right to see costs
    margin_percent: Decimal | None
    receivable: Decimal
    overdue: Decimal
    unallocated: Decimal
    orders_waiting: int
    orders_open: int
    credit_notes_waiting: int


def sales(ctx: TenantContext, days: int) -> SalesPart | None:
    """None before the first order."""
    db, t = ctx.db, ctx.tenant_id
    if not db.execute(select(SalesOrder.id).where(SalesOrder.tenant_id == t).limit(1)).first():
        return None
    day = today(ctx)
    since = day - timedelta(days=days)

    def of(model: Any, *columns: Any) -> Any:
        return (
            select(*columns)
            .select_from(model)
            .join(Customer, (Customer.tenant_id == model.tenant_id) & (Customer.id == model.customer_id))
            .where(model.tenant_id == t, customers.visible(ctx))
        )

    def total(column: Any) -> Any:
        return func.coalesce(func.sum(column), 0)

    invoiced, number = db.execute(
        of(Invoice, total(Invoice.net), func.count()).where(Invoice.issued_on >= since)
    ).one()
    credited = db.execute(
        of(CreditNote, total(CreditNote.net)).where(
            CreditNote.status == "issued", CreditNote.issued_on >= since
        )
    ).scalar_one()
    net, profit = invoiced - credited, None
    if sees_value(ctx):
        cost = db.execute(
            of(Invoice, total(InvoiceItem.cost))
            .join(
                InvoiceItem,
                (InvoiceItem.tenant_id == Invoice.tenant_id) & (InvoiceItem.invoice_id == Invoice.id),
            )
            .where(Invoice.issued_on >= since)
        ).scalar_one()
        # Invoiced goods that came back are in the stock again.
        back = db.execute(
            of(SalesOrder, total(SalesReturnItem.cost - SalesReturnItem.uninvoiced_cost))
            .join(
                Delivery, (Delivery.tenant_id == SalesOrder.tenant_id) & (Delivery.order_id == SalesOrder.id)
            )
            .join(
                DeliveryItem,
                (DeliveryItem.tenant_id == Delivery.tenant_id) & (DeliveryItem.delivery_id == Delivery.id),
            )
            .join(
                SalesReturnItem,
                (SalesReturnItem.tenant_id == DeliveryItem.tenant_id)
                & (SalesReturnItem.delivery_item_id == DeliveryItem.id),
            )
            .join(
                SalesReturn,
                (SalesReturn.tenant_id == SalesReturnItem.tenant_id)
                & (SalesReturn.id == SalesReturnItem.return_id),
            )
            .where(func.date(func.timezone(ctx.tenant.timezone, SalesReturn.created_at)) >= since)
        ).scalar_one()
        profit = net - cost + back
    left = Invoice.total - Invoice.paid - Invoice.credited
    receivable, overdue = db.execute(
        of(Invoice, total(left), func.coalesce(func.sum(left).filter(Invoice.due_on < day), 0)).where(
            left > 0
        )
    ).one()
    status = {
        s: n
        for s, n in db.execute(of(SalesOrder, SalesOrder.status, func.count()).group_by(SalesOrder.status))
    }
    return SalesPart(
        own_only=not ctx.grants.has("customer:read_all"),
        net_sales=net,
        invoices=number,
        gross_profit=profit,
        margin_percent=round(profit / net * 100, 1) if profit is not None and net > 0 else None,
        receivable=receivable,
        overdue=overdue,
        unallocated=db.execute(
            of(
                CustomerPayment,
                total(CustomerPayment.amount - CustomerPayment.allocated - CustomerPayment.refunded),
            ).where(CustomerPayment.reversed_at.is_(None))
        ).scalar_one(),
        orders_waiting=status.get("submitted", 0),
        orders_open=status.get("confirmed", 0),
        credit_notes_waiting=db.execute(
            of(CreditNote, func.count()).where(CreditNote.status == "submitted")
        ).scalar_one(),
    )
