"""Messages of payment providers about money that arrived. Only a sandbox exists.

Each message must prove where it comes from. Here that is a header `X-TI-Signature: t=<unix time>,v1=<hex>`,
where v1 is HMAC-SHA256 over `<time>.<body>` with the secret. M-Pesa (Daraja) does not sign what it sends, so
an adapter for it has to look the transaction up at Safaricom first, see docs/runbooks/connections.md.
"""

import hashlib
import hmac
import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

TOLERANCE_SECONDS = 300
_HEADER = re.compile(r"t=(\d{10}),v1=([0-9a-f]{64})")


class Notice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: Annotated[
        str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9-]{4,60}$")
    ]
    amount: Annotated[Decimal, Field(gt=0, max_digits=16, decimal_places=2)]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    account_reference: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""
    paid_at: AwareDatetime


def sign(secret: str, body: bytes, moment: datetime) -> str:
    stamp = str(int(moment.timestamp()))
    digest = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"t={stamp},v1={digest}"


def verify(secret: str, body: bytes, header: str, now: datetime) -> bool:
    found = _HEADER.fullmatch(header)
    if not found:
        return False
    stamp, given = found.groups()
    expected = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, given) and abs(now.timestamp() - int(stamp)) <= TOLERANCE_SECONDS
