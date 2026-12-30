"""Documents as PDF, made when somebody asks and never stored.

Every text from people goes through `_p`, which escapes it: the PDF library reads markup that could
otherwise load
files or addresses. The layout is the same for all documents; what they say is decided here.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID
from xml.sax.saxutils import escape  # nosec B406
from zoneinfo import ZoneInfo

from reportlab import rl_config
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core.errors import Conflict
from app.domains.customers import service as customers
from app.domains.purchasing.routes import order_out as purchase_order
from app.domains.sales import billing, views
from app.domains.sales.schemas import InvoiceLineOut, LineOut
from app.domains.sourcing.service import get_supplier, today
from app.security.authz import TenantContext

rl_config.trustedSchemes = []  # A second lock besides `escape`: no picture is ever fetched
rl_config.trustedHosts = []

ASSETS = Path(__file__).parents[2] / "assets"
pdfmetrics.registerFont(TTFont("Doc", ASSETS / "DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("Doc-Bold", ASSETS / "DejaVuSans-Bold.ttf"))

INK, GREY, RULE = HexColor("#17212b"), HexColor("#4a5763"), HexColor("#c3cad1")
_TEXT = ParagraphStyle("text", fontName="Doc", fontSize=9, leading=12.5, textColor=INK, wordWrap="LTR")
STYLES = {
    "text": _TEXT,
    "small": ParagraphStyle("small", _TEXT, fontSize=8, leading=11, textColor=GREY),
    "bold": ParagraphStyle("bold", _TEXT, fontName="Doc-Bold"),
    "right": ParagraphStyle("right", _TEXT, alignment=TA_RIGHT),
    "right_bold": ParagraphStyle("right_bold", _TEXT, fontName="Doc-Bold", alignment=TA_RIGHT),
    "seller": ParagraphStyle("seller", _TEXT, fontName="Doc-Bold", fontSize=12, leading=16),
    "title": ParagraphStyle("title", _TEXT, fontName="Doc-Bold", fontSize=18, leading=23, alignment=TA_RIGHT),
}
WIDTH = A4[0] - 36 * mm


def _p(text: object, style: str = "text") -> Paragraph:
    return Paragraph(escape(str(text)).replace("\n", "<br/>"), STYLES[style])


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


def _price(value: Decimal) -> str:
    """Two decimals, or as many as the price has."""
    places = -int(value.normalize().as_tuple().exponent)
    return f"{value:,.{max(places, 2)}f}"


def _day(value: date | None) -> str:
    return f"{value.day} {value:%B %Y}" if value else ""


@dataclass
class Doc:
    title: str
    number: str
    seller: dict[str, Any]
    party_label: str
    party: dict[str, Any]
    facts: list[tuple[str, str]]
    notice: str = ""
    columns: list[tuple[str, float, bool]] = field(default_factory=list)  # Name, share of the width, a number
    rows: list[list[str]] = field(default_factory=list)
    totals: list[tuple[str, str]] = field(default_factory=list)
    notes: list[tuple[str, str]] = field(default_factory=list)
    sign: list[str] = field(default_factory=list)


class _Numbered(Canvas):
    """Knows how many pages there are only at the end."""

    footer = ""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._pages: list[dict[str, Any]] = []

    def showPage(self) -> None:
        self._pages.append(dict(self.__dict__))
        self._startPage()  # type: ignore[attr-defined]

    def save(self) -> None:
        for state in self._pages:
            self.__dict__.update(state)
            self.setFont("Doc", 7.5)
            self.setFillColor(GREY)
            self.drawString(18 * mm, 11 * mm, self.footer[:110])
            self.drawRightString(
                A4[0] - 18 * mm, 11 * mm, f"Page {self.getPageNumber()} of {len(self._pages)}"
            )
            super().showPage()
        super().save()


def _blocks(rows: Sequence[tuple[str, str]]) -> list[Any]:
    return [KeepTogether([Spacer(1, 4 * mm), _p(name, "bold"), _p(text)]) for name, text in rows if text]


def render(doc: Doc) -> bytes:
    s, party = doc.seller, doc.party
    contact = [s.get("address", ""), " / ".join(x for x in (s.get("phone"), s.get("email")) if x)]
    if s.get("tax_pin"):
        contact.append(f"Tax PIN: {s['tax_pin']}")
    facts = Table([[_p(k, "small"), _p(v)] for k, v in doc.facts if v], colWidths=[30 * mm, 48 * mm])
    facts.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 1),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))  # fmt: skip
    to = [_p(doc.party_label, "small"), _p(party["name"], "bold")]
    to += [
        _p(x)
        for x in (party.get("address"), f"Tax PIN: {party['tax_pin']}" if party.get("tax_pin") else "")
        if x
    ]
    top = Table(
        [
            [[_p(s["legal_name"], "seller"), *(_p(x, "small") for x in contact if x)],
             [_p(doc.title, "title"), _p(doc.number, "right")]],
            [to, facts],
        ],
        colWidths=[WIDTH - 82 * mm, 82 * mm],
    )  # fmt: skip
    top.setStyle(
        TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, -1), 0),
            ("RIGHTPADDING", (1, 0), (1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, 0), 14),
            ("LINEABOVE", (0, 1), (-1, 1), 0.6, RULE), ("TOPPADDING", (0, 1), (-1, 1), 9),
        ])
    )  # fmt: skip
    story: list[Any] = [top]
    if doc.notice:
        box = Table([[_p(doc.notice, "small")]], colWidths=[WIDTH])
        box.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, RULE), ("TOPPADDING", (0, 0), (-1, -1), 5),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))  # fmt: skip
        story += [Spacer(1, 4 * mm), box]
    if doc.columns:
        head = [_p(name, "right_bold" if number else "bold") for name, _, number in doc.columns]
        body = [
            [_p(cell, "right" if doc.columns[n][2] else "text") for n, cell in enumerate(row)]
            for row in doc.rows
        ]
        lines = Table([head, *body], colWidths=[WIDTH * share for _, share, _ in doc.columns], repeatRows=1)
        lines.setStyle(
            TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 0.9, INK),
                ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE), ("LEFTPADDING", (0, 0), (0, -1), 0),
                ("RIGHTPADDING", (-1, 0), (-1, -1), 0), ("LEFTPADDING", (1, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-2, -1), 4),
            ])
        )  # fmt: skip
        story += [Spacer(1, 7 * mm), lines]
    if doc.totals:
        last = len(doc.totals) - 1
        rows = [
            [_p(k, "bold" if n == last else "text"), _p(v, "right_bold" if n == last else "right")]
            for n, (k, v) in enumerate(doc.totals)
        ]
        sums = Table(rows, colWidths=[45 * mm, 40 * mm], hAlign="RIGHT")
        sums.setStyle(
            TableStyle([("LINEABOVE", (0, -1), (-1, -1), 0.9, INK), ("RIGHTPADDING", (1, 0), (1, -1), 0)])
        )
        story += [Spacer(1, 3 * mm), KeepTogether([sums])]
    story += _blocks(doc.notes)
    if doc.sign:
        cells = Table(
            [[_p(x, "small") for x in doc.sign]],
            colWidths=[WIDTH / len(doc.sign)] * len(doc.sign),
            rowHeights=[40],
        )
        cells.setStyle(
            TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.6, INK), ("VALIGN", (0, 0), (-1, -1), "TOP")])
        )
        story += [KeepTogether([Spacer(1, 10 * mm), cells])]
    out = BytesIO()  # The margins leave out the 6 points that the library adds itself
    template = SimpleDocTemplate(
        out, pagesize=A4, leftMargin=18 * mm - 6,
        rightMargin=18 * mm - 6, topMargin=16 * mm, bottomMargin=20 * mm,
        title=f"{doc.title} {doc.number}", author=s["legal_name"], creator="TradeIntel",
    )  # fmt: skip
    footer = f"{doc.title} {doc.number}"
    maker: Any = type("Numbered", (_Numbered,), {"footer": footer})
    template.build(story, canvasmaker=maker)
    return out.getvalue()


# --- Parts ----------------------------------------------------------------------------------------------


def _seller(ctx: TenantContext) -> dict[str, Any]:
    return billing.seller_of(ctx)


def _buyer(ctx: TenantContext, customer_id: UUID) -> dict[str, Any]:
    return billing.buyer_of(ctx, customers.get_customer(ctx, customer_id))


def fiscal_notice(ctx: TenantContext, reference: str | None, what: str) -> str:
    """This software reports nothing to a tax authority, and the paper says so."""
    if ctx.tenant.country_code == "KE":
        if reference:
            return f"KRA eTIMS reference: {reference}"
        return f"This {what} was not sent to KRA eTIMS and is not an electronic tax invoice."
    if reference:
        return f"Reference of the tax authority: {reference}"
    return f"This {what} was not sent to a tax authority."


def _priced(lines: Sequence[LineOut | InvoiceLineOut], charges_tax: bool, includes: bool) -> dict[str, Any]:
    discount = any(x.discount_percent for x in lines)
    shares = [("Item", 0.37, False), ("Quantity", 0.17, True), ("Price", 0.13, True)]
    if discount:
        shares.append(("Discount", 0.12, True))
    if charges_tax:
        shares.append(("Tax", 0.13, True))
    shares.append(("Amount", 0.17, True))
    scale = sum(s for _, s, _ in shares)
    rows = []
    for x in lines:
        name = x.description if isinstance(x, InvoiceLineOut) else f"{x.product} ({x.sku})"
        size = "" if x.units_per_pack == 1 else f"\n{x.unit_code} of {views.plain(x.units_per_pack)}"
        row = [f"{name}{size}", f"{views.plain(round(x.quantity, 4))} {x.unit_code}", _price(x.unit_price)]
        if discount:
            row.append(f"{views.plain(x.discount_percent)}%" if x.discount_percent else "")
        if charges_tax:
            row.append(f"{x.tax_code or ''} {views.plain(x.tax_percent)}%")
        rows.append([*row, _money(x.total if includes else x.net)])
    return {"columns": [(n, s / scale, right) for n, s, right in shares], "rows": rows}


def _totals(currency: str, net: Decimal, tax: Decimal, charges_tax: bool) -> list[tuple[str, str]]:
    total = (f"Total {currency}", _money(net + tax))
    return [("Before tax", _money(net)), ("Tax", _money(tax)), total] if charges_tax else [total]


def _price_basis(includes: bool, charges_tax: bool) -> str:
    if not charges_tax:
        return ""
    return "Prices and amounts include tax" if includes else "Prices and amounts are before tax"


# --- Documents ------------------------------------------------------------------------------------------


def quotation(ctx: TenantContext, quotation_id: UUID) -> tuple[str, bytes]:
    q = views.quotation_out(ctx, quotation_id)
    s, taxed = _seller(ctx), any(i.tax_code for i in q.items)
    return q.number, render(
        Doc(
            "Quotation",
            q.number,
            s,
            "For",
            _buyer(ctx, q.customer_id),
            [
                ("Date", _day(q.created_at.astimezone(ZoneInfo(ctx.tenant.timezone)).date())),
                ("Valid until", _day(q.valid_until)),
                ("Currency", q.currency),
                (
                    "Status",
                    "Draft, not binding"
                    if q.status == "draft"
                    else q.status.capitalize() * (q.status != "sent"),
                ),
            ],
            **_priced(q.items, taxed, q.includes_tax),
            totals=_totals(q.currency, q.net, q.tax, taxed),
            notes=[("Prices", _price_basis(q.includes_tax, taxed)), ("Notes", q.note)],
        )
    )


def pro_forma(ctx: TenantContext, order_id: UUID) -> tuple[str, bytes]:
    o = views.order_out(ctx, order_id)
    if o.status not in ("confirmed", "completed"):
        raise Conflict("Confirm the order first", code="invalid_transition")
    s, taxed = _seller(ctx), any(i.tax_code for i in o.items)
    return f"{o.number}-proforma", render(
        Doc(
            "Pro forma",
            o.number,
            s,
            "For",
            _buyer(ctx, o.customer_id),
            [("Date", _day(today(ctx))), ("Your reference", o.customer_reference), ("Currency", o.currency)],
            notice="This is a pro forma, not an invoice. It cannot be used to deduct tax.",
            **_priced(o.items, taxed, o.includes_tax),
            totals=_totals(o.currency, o.net, o.tax, taxed),
            notes=[("Prices", _price_basis(o.includes_tax, taxed)), ("Payment", s["payment_details"])],
        )
    )


def invoice(ctx: TenantContext, invoice_id: UUID) -> tuple[str, bytes]:
    """From what was stored when it was issued. Later changes of the settings do not touch it."""
    row, i = billing.get_invoice(ctx, invoice_id), views.invoice_out(ctx, invoice_id)
    taxed = bool(row.seller["charges_tax"])
    return i.number, render(
        Doc(
            "Invoice",
            i.number,
            row.seller,
            "To",
            row.buyer,
            [
                ("Date", _day(i.issued_on)),
                ("Due", _day(i.due_on)),
                ("Order", i.order_number),
                ("Currency", i.currency),
            ],
            notice=fiscal_notice(ctx, i.fiscal_reference, "invoice"),
            **_priced(i.items, taxed, i.includes_tax),
            totals=_totals(i.currency, i.net, i.tax, taxed),
            notes=[
                ("Prices", _price_basis(i.includes_tax, taxed)),
                ("Payment", row.seller["payment_details"]),
                ("Terms", row.seller["footer"]),
            ],
        )
    )


def credit_note(ctx: TenantContext, note_id: UUID) -> tuple[str, bytes]:
    n = views.credit_out(ctx, note_id)
    if n.number is None:
        raise Conflict("This credit note was not issued", code="invalid_transition")
    row = billing.get_invoice(ctx, n.invoice_id)
    taxed = bool(row.seller["charges_tax"])
    rows = [
        [i.description, f"{views.plain(c.quantity)} {unit}" if c.quantity else "Price reduction",
         *([f"{i.tax_code or ''} {views.plain(i.tax_percent)}%"] if taxed else []), _money(c.net + c.tax)]
        for c, i, unit in views.credit_lines(ctx, n.id)
    ]  # fmt: skip
    columns = [("Item", 0.46, False), ("Quantity", 0.22, True), ("Tax", 0.12, True), ("Amount", 0.20, True)]
    if not taxed:
        columns = [("Item", 0.5, False), ("Quantity", 0.25, True), ("Amount", 0.25, True)]
    return n.number, render(
        Doc(
            "Credit note", n.number, row.seller, "To", row.buyer,
            [("Date", _day(n.issued_on)), ("For invoice", f"{row.number} of {_day(row.issued_on)}"),
             ("Currency", n.currency)],
            notice=fiscal_notice(ctx, n.fiscal_reference, "credit note"), columns=columns, rows=rows,
            totals=_totals(n.currency, n.net, n.tax, taxed), notes=[("Reason", n.reason)],
        )
    )  # fmt: skip


METHODS = {"cash": "Cash", "mpesa": "M-Pesa", "bank": "Bank transfer", "cheque": "Cheque", "other": "Other"}


def receipt(ctx: TenantContext, payment_id: UUID) -> tuple[str, bytes]:
    p = views.payment_out(ctx, payment_id)
    settled = ", ".join(p.invoices)
    if p.unallocated:
        settled += f"{'; ' if settled else ''}{p.currency} {_money(p.unallocated)} kept on account"
    return p.number, render(
        Doc(
            "Receipt",
            p.number,
            _seller(ctx),
            "Received from",
            _buyer(ctx, p.customer_id),
            [
                ("Date received", _day(p.received_on)),
                ("Paid by", METHODS[p.method]),
                ("Reference", p.reference),
            ],
            notice="REVERSED. This receipt is no longer valid." if p.reversed_at else "",
            totals=[(f"Received {p.currency}", _money(p.amount))],
            notes=[("Used for", settled)],
        )
    )


def delivery_note(ctx: TenantContext, delivery_id: UUID) -> tuple[str, bytes]:
    """No prices: the driver and whoever signs need none."""
    d = views.delivery_out(ctx, delivery_id)
    if d.status == "cancelled":
        raise Conflict("This delivery was cancelled", code="invalid_transition")
    s = _seller(ctx)
    return d.number, render(
        Doc(
            "Delivery note", d.number, {k: v for k, v in s.items() if k != "tax_pin"}, "Deliver to",
            {"name": d.customer_name, "address": d.deliver_to},
            [("Order", d.order_number), ("Your reference", d.customer_reference), ("From", d.warehouse_name),
             ("Left on", _day(d.dispatched_at.astimezone(ZoneInfo(ctx.tenant.timezone)).date())
              if d.dispatched_at else "Not yet"), ("Carrier", d.carrier or "")],
            columns=[("Item", 0.52, False), ("Batch", 0.24, False), ("Quantity", 0.24, True)],
            rows=[[f"{i.product} ({i.sku})", i.batch_number, f"{views.plain(i.quantity)} {i.base_unit_code}"]
                  for i in d.items],
            sign=["Received in good condition by (name)", "Signature", "Date"],
        )
    )  # fmt: skip


def account_statement(
    ctx: TenantContext, customer_id: UUID, from_day: date, to_day: date
) -> tuple[str, bytes]:
    x = billing.statement(ctx, customer_id, from_day, to_day)
    kinds = {
        "invoice": "Invoice",
        "credit_note": "Credit note",
        "payment": "Payment",
        "reversal": "Payment reversed",
        "refund": "Paid back",
    }
    s = _seller(ctx)
    return f"Statement-{to_day}", render(
        Doc(
            "Statement",
            f"{_day(from_day)} to {_day(to_day)}",
            s,
            "For",
            _buyer(ctx, customer_id),
            [("Currency", x.currency), ("Printed on", _day(today(ctx)))],
            columns=[
                ("Date", 0.2, False),
                ("Document", 0.36, False),
                ("Amount", 0.22, True),
                ("Balance", 0.22, True),
            ],
            rows=[
                ["", "Balance before", "", _money(x.opening)],
                *(
                    [_day(i.day), f"{kinds[i.kind]} {i.number}", _money(i.amount), _money(i.balance)]
                    for i in x.lines
                ),
            ],
            totals=[(f"Balance {x.currency}", _money(x.closing))],
            notes=[("Payment", s["payment_details"])],
        )
    )


def purchase_order_pdf(ctx: TenantContext, order_id: UUID) -> tuple[str, bytes]:
    o = purchase_order(ctx, order_id)
    if o.status in ("draft", "pending", "cancelled"):
        raise Conflict("Only an approved order can be printed", code="invalid_transition")
    supplier, s = get_supplier(ctx, o.supplier_id), _seller(ctx)
    discount = o.discount or Decimal(0)
    total = o.total or Decimal(0)
    return o.number, render(
        Doc(
            "Purchase order",
            o.number,
            s,
            "Supplier",
            {"name": supplier.name, "address": supplier.country_code},
            [
                (
                    "Date",
                    _day(
                        o.approved_at.astimezone(ZoneInfo(ctx.tenant.timezone)).date()
                        if o.approved_at
                        else None
                    ),
                ),
                ("Revision", str(o.revision) if o.revision > 1 else ""),
                ("Your reference", o.supplier_reference or ""),
                ("Delivery terms", f"{o.incoterm} {o.named_place}"),
                ("Expected", _day(o.expected_on)),
                ("Currency", o.currency),
            ],
            columns=[
                ("Item", 0.44, False),
                ("Quantity", 0.2, True),
                ("Price", 0.16, True),
                ("Amount", 0.2, True),
            ],
            rows=[
                [
                    f"{i.product} ({i.sku})"
                    + (
                        "" if i.units_per_pack == 1 else f"\n{i.unit_code} of {views.plain(i.units_per_pack)}"
                    ),
                    f"{views.plain(i.quantity)} {i.unit_code}",
                    _price(i.unit_price or Decimal(0)),
                    _money(i.line_total or Decimal(0)),
                ]
                for i in o.items
            ],
            totals=[
                *([("Discount", f"-{_money(discount)}")] if discount else []),
                (f"Total {o.currency}", _money(total)),
            ],
            notes=[("Payment terms", o.payment_terms)],
        )
    )
