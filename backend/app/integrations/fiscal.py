"""Tax authorities, behind one interface. Only a sandbox exists.

A real adapter, for example for the OSCU interface of KRA eTIMS, needs onboarding, a device and
certification by the
authority. It has to follow the authority's own current specification, use one fixed host, and be tested
there first.
What such an adapter must do is listed in docs/runbooks/connections.md.
"""

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class FiscalLine:
    item_code: str
    description: str
    quantity: Decimal
    unit: str
    tax_code: str
    tax_percent: Decimal
    net: Decimal
    tax: Decimal


@dataclass(frozen=True)
class FiscalDocument:
    """All that an authority may ask for. `original` is the number of the invoice that a credit note
    corrects."""

    kind: str
    number: str
    original: str | None
    issued_on: str
    seller_pin: str
    buyer_pin: str
    currency: str
    net: Decimal
    tax: Decimal
    lines: tuple[FiscalLine, ...]


@dataclass(frozen=True)
class Receipt:
    reference: str
    verification_url: str | None


class Refused(Exception):
    """The authority will not accept this document, however often it is sent."""


class Unreachable(Exception):
    """Try again later. The same number must not be counted twice by the authority."""


class FiscalProvider(Protocol):
    name: str
    is_sandbox: bool

    def submit(self, document: FiscalDocument) -> Receipt: ...


class Sandbox:
    """Answers here, sends nothing. Its references say what they are. A document of 13.13 is refused, to
    try that."""

    name = "sandbox"
    is_sandbox = True

    def submit(self, document: FiscalDocument) -> Receipt:
        if document.net + document.tax == Decimal("13.13"):
            raise Refused("sandbox_refusal")
        digest = hashlib.sha256(f"{document.kind}|{document.number}".encode()).hexdigest()[:12].upper()
        return Receipt(f"SANDBOX-{digest}", None)


def provider(name: str) -> FiscalProvider:
    if name != "sandbox":
        raise ValueError("unknown fiscal provider")
    return Sandbox()
