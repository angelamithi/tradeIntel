import re
from collections.abc import Callable
from datetime import date, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import require
from app.core import idempotency
from app.core.idempotency import IdempotencyKey, RequiredIdempotencyKey
from app.core.pagination import Page, PageParams, page_params, paginate
from app.domains.access.schemas import ReasonIn
from app.domains.customers.models import Customer
from app.domains.purchasing.schemas import DecisionIn
from app.domains.sales import billing, deliveries, orders, pdf, settings, views
from app.domains.sales.models import (
    CreditNote,
    CustomerPayment,
    Delivery,
    Invoice,
    PriceList,
    Quotation,
    SalesOrder,
    SalesTaxRate,
)
from app.domains.sales.schemas import (
    AccountOut,
    AgeRow,
    AllocateIn,
    ConvertIn,
    CreditNoteIn,
    CreditNoteRow,
    CustomerPaymentIn,
    CustomerPaymentOut,
    DeliveredIn,
    DeliveryIn,
    DeliveryOut,
    DeliveryRow,
    DeliveryStatus,
    DispatchIn,
    FiscalIn,
    InvoiceIn,
    InvoiceOut,
    InvoicePreview,
    InvoiceRow,
    PickOut,
    PriceIn,
    PriceListIn,
    PriceListOut,
    PriceListPatch,
    PriceOut,
    ProductTaxIn,
    QuotationIn,
    QuotationOut,
    QuotationPut,
    QuotationRow,
    QuoteStatus,
    ReturnIn,
    SalesOrderIn,
    SalesOrderOut,
    SalesOrderPut,
    SalesOrderRow,
    SalesOrderStatus,
    SettingsIn,
    SettingsOut,
    StatementOut,
    TaxRateIn,
    TaxRateOut,
    TermsIn,
    VersionIn,
)
from app.domains.sourcing.service import today
from app.security.authz import TenantContext

router = APIRouter(tags=["sales"])
Paging = Annotated[PageParams, Depends(page_params)]
Search = Annotated[str | None, Query(max_length=60)]
View = Annotated[TenantContext, require("sale:read")]
Sell = Annotated[TenantContext, require("sale:create")]
Approve = Annotated[TenantContext, require("sale:approve")]
Handle = Annotated[TenantContext, require("sale:create", "sale:approve")]
Prices = Annotated[TenantContext, require("sale:read", "price:manage")]
Price = Annotated[TenantContext, require("price:manage")]
Tax = Annotated[TenantContext, require("tax:manage")]
Deliver = Annotated[TenantContext, require("delivery:manage")]
SeeDelivery = Annotated[TenantContext, require("delivery:manage", "sale:read")]
Bill = Annotated[TenantContext, require("invoice:issue")]
Credit = Annotated[TenantContext, require("credit_note:approve")]
Cash = Annotated[TenantContext, require("receivable:record")]


def _once[M: BaseModel](
    ctx: TenantContext, response: Response, key: Any, operation: str, body: BaseModel, model: type[M],
    action: Callable[[], M],
) -> M:  # fmt: skip
    return idempotency.run(
        ctx.db, response, key=key, tenant_id=ctx.tenant_id, user_id=ctx.user_id, operation=operation, body=body,
        model=model, action=action,
    )  # fmt: skip


def _pdf(made: tuple[str, bytes]) -> Response:
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", made[0])
    headers = {
        "Content-Disposition": f'attachment; filename="{name}.pdf"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    return Response(made[1], media_type="application/pdf", headers=headers)


PDF: dict[str, Any] = {"response_class": Response, "responses": {200: {"content": {"application/pdf": {}}}}}

# --- Settings -------------------------------------------------------------------------------------------


def _settings(ctx: TenantContext) -> SettingsOut:
    s = settings.get_settings(ctx)
    return SettingsOut(**s.model_dump(), is_ready=bool(s.legal_name))


@router.get("/sales-settings")
def get_settings(ctx: Annotated[TenantContext, require("sale:read", "tax:manage")]) -> SettingsOut:
    return _settings(ctx)


@router.put("/sales-settings")
def set_settings(body: SettingsIn, ctx: Tax) -> SettingsOut:
    settings.set_settings(ctx, body)
    return _settings(ctx)


@router.get("/sales-tax-rates")
def list_tax_rates(
    ctx: Annotated[TenantContext, require("sale:read", "price:manage", "tax:manage")],
) -> list[TaxRateOut]:
    rows = ctx.db.execute(
        select(SalesTaxRate)
        .where(SalesTaxRate.tenant_id == ctx.tenant_id)
        .order_by(SalesTaxRate.code, SalesTaxRate.effective_from.desc(), SalesTaxRate.created_at.desc())
        .limit(500)
    ).scalars()
    return [TaxRateOut.model_validate(r) for r in rows]


@router.post("/sales-tax-rates", status_code=201)
def add_tax_rate(body: TaxRateIn, ctx: Tax) -> TaxRateOut:
    return TaxRateOut.model_validate(settings.add_rate(ctx, body))


@router.post("/sales-tax-rates/{rate_id}/withdraw", status_code=204)
def withdraw_tax_rate(rate_id: UUID, body: ReasonIn, ctx: Tax) -> None:
    settings.withdraw_rate(ctx, rate_id, body.reason)


@router.put("/product-taxes", status_code=204)
def set_product_tax(body: ProductTaxIn, ctx: Tax) -> None:
    settings.set_product_tax(ctx, body)


# --- Price lists ----------------------------------------------------------------------------------------


@router.get("/price-lists")
def list_price_lists(ctx: Prices) -> list[PriceListOut]:
    rows = ctx.db.execute(
        select(PriceList)
        .where(PriceList.tenant_id == ctx.tenant_id)
        .order_by(PriceList.is_default.desc(), PriceList.name)
    ).scalars()
    return [PriceListOut.model_validate(r) for r in rows]


@router.post("/price-lists", status_code=201)
def create_price_list(body: PriceListIn, ctx: Price) -> PriceListOut:
    return PriceListOut.model_validate(settings.create_list(ctx, body))


@router.patch("/price-lists/{list_id}")
def update_price_list(list_id: UUID, body: PriceListPatch, ctx: Price) -> PriceListOut:
    return PriceListOut.model_validate(settings.update_list(ctx, list_id, body))


@router.get("/price-lists/{list_id}/prices")
def list_prices(list_id: UUID, ctx: Prices, q: Search = None) -> list[PriceOut]:
    """Up to 500, by product. Costs and margins only for those who may see them."""
    return views.price_rows(ctx, list_id, q)


@router.post("/price-lists/{list_id}/prices", status_code=204)
def set_price(list_id: UUID, body: PriceIn, ctx: Price) -> None:
    settings.set_price(ctx, list_id, body)


# --- Customers ------------------------------------------------------------------------------------------


@router.get("/customers/{customer_id}/account")
def get_account(customer_id: UUID, ctx: View) -> AccountOut:
    return views.account(ctx, customer_id)


@router.put("/customers/{customer_id}/terms")
def set_terms(
    customer_id: UUID, body: TermsIn, ctx: Annotated[TenantContext, require("credit:manage")]
) -> AccountOut:
    settings.set_terms(ctx, customer_id, body)
    return views.account(ctx, customer_id)


@router.get("/customers/{customer_id}/statement")
def get_statement(
    customer_id: UUID, ctx: View, from_day: date | None = None, to_day: date | None = None
) -> StatementOut:
    """Without dates: the last 90 days."""
    return billing.statement(ctx, customer_id, *_period(ctx, from_day, to_day))


def _period(ctx: TenantContext, from_day: date | None, to_day: date | None) -> tuple[date, date]:
    end = to_day or today(ctx)
    return from_day or max(end, date(1, 4, 1)) - timedelta(days=90), end


@router.get("/customers/{customer_id}/statement/pdf", **PDF)
def print_statement(
    customer_id: UUID, ctx: View, from_day: date | None = None, to_day: date | None = None
) -> Response:
    return _pdf(pdf.account_statement(ctx, customer_id, *_period(ctx, from_day, to_day)))


@router.get("/receivables")
def list_receivables(ctx: View) -> list[AgeRow]:
    """By customer and days after the due date. Up to 500 customers, the largest first."""
    return [AgeRow(**r) for r in billing.ageing(ctx)]


# --- Quotations -----------------------------------------------------------------------------------------


@router.get("/quotations")
def list_quotations(
    ctx: View,
    page: Paging,
    status: QuoteStatus | None = None,
    customer_id: UUID | None = None,
    q: Search = None,
) -> Page[QuotationRow]:
    stmt = _filter(views.quotations(ctx), Quotation, status, customer_id, q)
    return paginate(ctx.db, stmt, Quotation, page, lambda r: views.quotation_row(ctx, r))


def _filter(stmt: Any, model: Any, status: str | None, customer_id: UUID | None, q: str | None) -> Any:
    if status:
        stmt = stmt.where(model.status == status)
    if customer_id:
        stmt = stmt.where(model.customer_id == customer_id)
    if q:
        stmt = stmt.where(
            model.number.icontains(q, autoescape=True) | Customer.name.icontains(q, autoescape=True)
        )
    return stmt


@router.post("/quotations", status_code=201)
def create_quotation(
    body: QuotationIn, response: Response, ctx: Sell, key: IdempotencyKey = None
) -> QuotationOut:
    return _once(
        ctx, response, key, "POST /quotations", body, QuotationOut,
        lambda: views.quotation_out(ctx, orders.create_quotation(ctx, body)),
    )  # fmt: skip


@router.get("/quotations/{quotation_id}")
def get_quotation(quotation_id: UUID, ctx: View) -> QuotationOut:
    return views.quotation_out(ctx, quotation_id)


@router.put("/quotations/{quotation_id}")
def update_quotation(quotation_id: UUID, body: QuotationPut, ctx: Sell) -> QuotationOut:
    orders.update_quotation(ctx, quotation_id, body)
    return views.quotation_out(ctx, quotation_id)


@router.get("/quotations/{quotation_id}/pdf", **PDF)
def print_quotation(quotation_id: UUID, ctx: View) -> Response:
    return _pdf(pdf.quotation(ctx, quotation_id))


@router.post("/quotations/{quotation_id}/send")
def send_quotation(quotation_id: UUID, body: VersionIn, ctx: Sell) -> QuotationOut:
    """Marks it as given to the customer. Sends nothing by itself."""
    orders.send_quotation(ctx, quotation_id, body.version)
    return views.quotation_out(ctx, quotation_id)


@router.post("/quotations/{quotation_id}/decline")
def decline_quotation(quotation_id: UUID, body: ReasonIn, ctx: Sell) -> QuotationOut:
    orders.close_quotation(ctx, quotation_id, body.reason, declined=True)
    return views.quotation_out(ctx, quotation_id)


@router.post("/quotations/{quotation_id}/cancel")
def cancel_quotation(quotation_id: UUID, body: ReasonIn, ctx: Sell) -> QuotationOut:
    orders.close_quotation(ctx, quotation_id, body.reason, declined=False)
    return views.quotation_out(ctx, quotation_id)


@router.post("/quotations/{quotation_id}/order", status_code=201)
def order_quotation(quotation_id: UUID, body: ConvertIn, ctx: Sell) -> SalesOrderOut:
    """Makes a draft order at the quoted prices. A quotation becomes one order at most."""
    return views.order_out(ctx, orders.convert_quotation(ctx, quotation_id, body))


# --- Orders ---------------------------------------------------------------------------------------------


@router.get("/sales-orders")
def list_orders(
    ctx: View,
    page: Paging,
    status: SalesOrderStatus | None = None,
    customer_id: UUID | None = None,
    q: Search = None,
) -> Page[SalesOrderRow]:
    stmt = _filter(views.sales_orders(ctx), SalesOrder, status, customer_id, q)
    return paginate(ctx.db, stmt, SalesOrder, page, views.order_row)


@router.post("/sales-orders", status_code=201)
def create_order(
    body: SalesOrderIn, response: Response, ctx: Sell, key: IdempotencyKey = None
) -> SalesOrderOut:
    return _once(
        ctx, response, key, "POST /sales-orders", body, SalesOrderOut,
        lambda: views.order_out(ctx, orders.create_order(ctx, body)),
    )  # fmt: skip


@router.get("/sales-orders/{order_id}")
def get_order(order_id: UUID, ctx: View) -> SalesOrderOut:
    return views.order_out(ctx, order_id)


@router.put("/sales-orders/{order_id}")
def update_order(order_id: UUID, body: SalesOrderPut, ctx: Sell) -> SalesOrderOut:
    orders.update_order(ctx, order_id, body)
    return views.order_out(ctx, order_id)


@router.get("/sales-orders/{order_id}/pro-forma", **PDF)
def print_pro_forma(order_id: UUID, ctx: View) -> Response:
    return _pdf(pdf.pro_forma(ctx, order_id))


@router.post("/sales-orders/{order_id}/submit")
def submit_order(order_id: UUID, body: VersionIn, ctx: Sell) -> SalesOrderOut:
    """Confirms the order, or hands it to somebody who may approve it. `reasons` says why."""
    orders.submit_order(ctx, order_id, body.version)
    return views.order_out(ctx, order_id)


@router.post("/sales-orders/{order_id}/approve")
def approve_order(order_id: UUID, body: VersionIn, ctx: Approve) -> SalesOrderOut:
    orders.approve_order(ctx, order_id, body.version, "")
    return views.order_out(ctx, order_id)


@router.post("/sales-orders/{order_id}/return")
def return_order(order_id: UUID, body: ReasonIn, ctx: Handle) -> SalesOrderOut:
    """Back to a draft, by the approver or whoever submitted it."""
    orders.return_order(ctx, order_id, body.reason)
    return views.order_out(ctx, order_id)


@router.post("/sales-orders/{order_id}/release")
def release_order(order_id: UUID, body: ReasonIn, ctx: Approve) -> SalesOrderOut:
    """Lets the goods leave before they are paid."""
    orders.release_order(ctx, order_id, body.reason)
    return views.order_out(ctx, order_id)


@router.post("/sales-orders/{order_id}/reserve")
def reserve_order(order_id: UUID, ctx: Sell) -> SalesOrderOut:
    """Reserve goods that arrived since for what is still missing."""
    orders.allocate_order(ctx, order_id)
    return views.order_out(ctx, order_id)


@router.post("/sales-orders/{order_id}/cancel")
def cancel_order(order_id: UUID, body: ReasonIn, ctx: Handle) -> SalesOrderOut:
    orders.cancel_order(ctx, order_id, body.reason)
    return views.order_out(ctx, order_id)


@router.post("/sales-orders/{order_id}/close")
def close_order(order_id: UUID, body: ReasonIn, ctx: Handle) -> SalesOrderOut:
    """The rest will not be delivered."""
    orders.close_order(ctx, order_id, body.reason)
    return views.order_out(ctx, order_id)


@router.get("/sales-orders/{order_id}/invoice-preview")
def preview_invoice(order_id: UUID, ctx: Bill) -> InvoicePreview:
    return views.preview(ctx, order_id)


# --- Deliveries -----------------------------------------------------------------------------------------


@router.get("/deliveries/to-pick")
def list_to_pick(ctx: Deliver) -> list[PickOut]:
    return views.to_pick(ctx)


@router.get("/deliveries")
def list_deliveries(
    ctx: SeeDelivery, page: Paging, status: DeliveryStatus | None = None, q: Search = None
) -> Page[DeliveryRow]:
    stmt = views.delivery_rows(ctx)
    if status:
        stmt = stmt.where(Delivery.status == status)
    if q:
        stmt = stmt.where(
            Delivery.number.icontains(q, autoescape=True)
            | SalesOrder.number.icontains(q, autoescape=True)
            | Customer.name.icontains(q, autoescape=True)
        )
    return paginate(ctx.db, stmt, Delivery, page, views.delivery_row)


@router.post("/deliveries", status_code=201)
def create_delivery(
    body: DeliveryIn, response: Response, ctx: Deliver, key: IdempotencyKey = None
) -> DeliveryOut:
    return _once(
        ctx, response, key, "POST /deliveries", body, DeliveryOut,
        lambda: views.delivery_out(ctx, deliveries.create_delivery(ctx, body)),
    )  # fmt: skip


@router.get("/deliveries/{delivery_id}")
def get_delivery(delivery_id: UUID, ctx: SeeDelivery) -> DeliveryOut:
    return views.delivery_out(ctx, delivery_id)


@router.get("/deliveries/{delivery_id}/pdf", **PDF)
def print_delivery(delivery_id: UUID, ctx: SeeDelivery) -> Response:
    return _pdf(pdf.delivery_note(ctx, delivery_id))


@router.post("/deliveries/{delivery_id}/pack")
def pack_delivery(delivery_id: UUID, ctx: Deliver) -> DeliveryOut:
    deliveries.pack(ctx, delivery_id)
    return views.delivery_out(ctx, delivery_id)


@router.post("/deliveries/{delivery_id}/cancel")
def cancel_delivery(delivery_id: UUID, body: ReasonIn, ctx: Deliver) -> DeliveryOut:
    deliveries.cancel(ctx, delivery_id, body.reason)
    return views.delivery_out(ctx, delivery_id)


@router.post("/deliveries/{delivery_id}/dispatch")
def dispatch_delivery(delivery_id: UUID, body: DispatchIn, ctx: Deliver) -> DeliveryOut:
    """The goods leave the stock."""
    deliveries.dispatch(ctx, delivery_id, body)
    return views.delivery_out(ctx, delivery_id)


@router.post("/deliveries/{delivery_id}/deliver")
def confirm_delivery(delivery_id: UUID, body: DeliveredIn, ctx: Deliver) -> DeliveryOut:
    deliveries.mark_delivered(ctx, delivery_id, body)
    return views.delivery_out(ctx, delivery_id)


@router.post("/deliveries/{delivery_id}/returns", status_code=201)
def return_goods(
    delivery_id: UUID, body: ReturnIn, response: Response, ctx: Deliver, key: RequiredIdempotencyKey
) -> DeliveryOut:
    def act() -> DeliveryOut:
        deliveries.take_back(ctx, delivery_id, body)
        return views.delivery_out(ctx, delivery_id)

    return _once(ctx, response, key, f"POST /deliveries/{delivery_id}/returns", body, DeliveryOut, act)


# --- Invoices -------------------------------------------------------------------------------------------


@router.get("/invoices")
def list_invoices(
    ctx: View, page: Paging, open_only: bool = False, overdue: bool = False, customer_id: UUID | None = None,
    q: Search = None,
) -> Page[InvoiceRow]:  # fmt: skip
    stmt = _filter(views.invoices(ctx), Invoice, None, customer_id, q)
    if open_only or overdue:
        stmt = stmt.where(Invoice.paid + Invoice.credited < Invoice.total)
    if overdue:
        stmt = stmt.where(Invoice.due_on < today(ctx))
    return paginate(ctx.db, stmt, Invoice, page, lambda r: views.invoice_row(ctx, r))


@router.post("/invoices", status_code=201)
def issue_invoice(body: InvoiceIn, response: Response, ctx: Bill, key: RequiredIdempotencyKey) -> InvoiceOut:
    """Everything that left for the order and was not invoiced. Cannot be changed afterwards."""
    return _once(
        ctx, response, key, "POST /invoices", body, InvoiceOut,
        lambda: views.invoice_out(ctx, billing.issue_invoice(ctx, body)),
    )  # fmt: skip


@router.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: UUID, ctx: View) -> InvoiceOut:
    return views.invoice_out(ctx, invoice_id)


@router.get("/invoices/{invoice_id}/pdf", **PDF)
def print_invoice(invoice_id: UUID, ctx: View) -> Response:
    return _pdf(pdf.invoice(ctx, invoice_id))


@router.put("/invoices/{invoice_id}/fiscal-reference")
def set_invoice_reference(invoice_id: UUID, body: FiscalIn, ctx: Bill) -> InvoiceOut:
    """The number the tax authority gave, for example from KRA eTIMS. Typed in; nothing is sent or checked."""
    billing.set_fiscal_reference(ctx, billing.get_invoice(ctx, invoice_id), body.reference)
    return views.invoice_out(ctx, invoice_id)


@router.get("/credit-notes")
def list_credit_notes(
    ctx: View,
    page: Paging,
    status: Annotated[str | None, Query(pattern="^(submitted|issued|rejected)$")] = None,
) -> Page[CreditNoteRow]:
    stmt = _filter(views.credit_notes(ctx), CreditNote, status, None, None)
    return paginate(ctx.db, stmt, CreditNote, page, lambda r: views.credit_row(ctx, r))


@router.post("/credit-notes", status_code=201)
def request_credit_note(
    body: CreditNoteIn, response: Response, ctx: Bill, key: RequiredIdempotencyKey
) -> CreditNoteRow:
    """Has no effect until somebody else approves it."""
    return _once(
        ctx, response, key, "POST /credit-notes", body, CreditNoteRow,
        lambda: views.credit_out(ctx, billing.request_credit(ctx, body)),
    )  # fmt: skip


@router.get("/credit-notes/{note_id}/pdf", **PDF)
def print_credit_note(note_id: UUID, ctx: View) -> Response:
    return _pdf(pdf.credit_note(ctx, note_id))


@router.post("/credit-notes/{note_id}/approve")
def approve_credit_note(note_id: UUID, body: DecisionIn, ctx: Credit) -> CreditNoteRow:
    billing.decide_credit(ctx, note_id, approve=True, note=body.note)
    return views.credit_out(ctx, note_id)


@router.post("/credit-notes/{note_id}/reject")
def reject_credit_note(note_id: UUID, body: DecisionIn, ctx: Credit) -> CreditNoteRow:
    billing.decide_credit(ctx, note_id, approve=False, note=body.note)
    return views.credit_out(ctx, note_id)


@router.put("/credit-notes/{note_id}/fiscal-reference")
def set_credit_note_reference(note_id: UUID, body: FiscalIn, ctx: Bill) -> CreditNoteRow:
    billing.set_fiscal_reference(ctx, billing.get_credit_note(ctx, note_id), body.reference)
    return views.credit_out(ctx, note_id)


# --- Payments -------------------------------------------------------------------------------------------


@router.get("/customer-payments")
def list_payments(
    ctx: View, page: Paging, customer_id: UUID | None = None, q: Search = None
) -> Page[CustomerPaymentOut]:
    stmt = views.payments(ctx)
    if customer_id:
        stmt = stmt.where(CustomerPayment.customer_id == customer_id)
    if q:
        stmt = stmt.where(
            CustomerPayment.number.icontains(q, autoescape=True)
            | CustomerPayment.reference.icontains(q, autoescape=True)
            | Customer.name.icontains(q, autoescape=True)
        )
    return paginate(ctx.db, stmt, CustomerPayment, page, lambda r: views.payment_row(ctx, r))


@router.post("/customer-payments", status_code=201)
def record_payment(
    body: CustomerPaymentIn, response: Response, ctx: Cash, key: RequiredIdempotencyKey
) -> CustomerPaymentOut:
    """Records money that arrived. Moves none."""
    return _once(
        ctx, response, key, "POST /customer-payments", body, CustomerPaymentOut,
        lambda: views.payment_out(ctx, billing.record_payment(ctx, body)),
    )  # fmt: skip


@router.get("/customer-payments/{payment_id}")
def get_payment(payment_id: UUID, ctx: View) -> CustomerPaymentOut:
    return views.payment_out(ctx, payment_id)


@router.get("/customer-payments/{payment_id}/pdf", **PDF)
def print_receipt(payment_id: UUID, ctx: View) -> Response:
    return _pdf(pdf.receipt(ctx, payment_id))


@router.post("/customer-payments/{payment_id}/allocate")
def allocate_payment(payment_id: UUID, body: AllocateIn, ctx: Cash) -> CustomerPaymentOut:
    billing.allocate_payment(ctx, payment_id, body.allocations)
    return views.payment_out(ctx, payment_id)


@router.post("/customer-payments/{payment_id}/reverse")
def reverse_payment(payment_id: UUID, body: ReasonIn, ctx: Cash) -> CustomerPaymentOut:
    billing.reverse_payment(ctx, payment_id, body.reason)
    return views.payment_out(ctx, payment_id)


@router.get("/purchase-orders/{order_id}/pdf", tags=["purchasing"], **PDF)
def print_purchase_order(
    order_id: UUID, ctx: Annotated[TenantContext, require("purchase:read_cost")]
) -> Response:
    return _pdf(pdf.purchase_order_pdf(ctx, order_id))
