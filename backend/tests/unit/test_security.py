import subprocess
import sys
from uuid import uuid4

import pytest
from pydantic import TypeAdapter, ValidationError

from app.core.errors import Unprocessable
from app.core.logging import _redact
from app.core.pagination import decode, encode
from app.domains.audit.service import csv_safe
from app.domains.identity.schemas import Email, NewPassword
from app.security import crypto
from app.security.authz import Grants


def grants(tenant=(), branches=None, owner=False):
    return Grants(frozenset(tenant), {k: frozenset(v) for k, v in (branches or {}).items()}, owner)


def test_branch_grant_does_not_reach_other_branches():
    b1, b2 = uuid4(), uuid4()
    g = grants(branches={b1: ["branch:update"]})
    assert g.has("branch:update", b1)
    assert not g.has("branch:update", b2)
    assert not g.has("branch:update")
    assert g.branch_filter("branch:update") == [b1]
    assert grants(["branch:update"]).branch_filter("branch:update") is None


def test_covers():
    b1 = uuid4()
    admin = grants(["a", "b"])
    assert admin.covers(grants(["a"]))
    assert admin.covers(grants(branches={b1: ["b"]}))
    assert not admin.covers(grants(["c"]))
    assert not grants(branches={b1: ["a"]}).covers(grants(["a"]))
    assert not admin.covers(grants(["a"], owner=True))


def test_grants_round_trip():
    g = grants(["a"], {uuid4(): ["b"]}, True)
    assert Grants.load(g.dump()) == g


def test_password_hashing():
    h = crypto.hash_password("correct horse")
    assert h.startswith("$argon2id$")
    assert crypto.verify_password(h, "correct horse")
    assert not crypto.verify_password(h, "wrong")
    assert not crypto.verify_password(None, "anything")


def test_encryption_is_randomised():
    assert crypto.encrypt("s") != crypto.encrypt("s")
    assert crypto.decrypt(crypto.encrypt("s")) == "s"


@pytest.mark.parametrize(
    "bad", ["short", "aaaaaaaaaaaaaaaa", "Password12345", "TradeIntel2026", "p@ssw0rd1234"]
)
def test_weak_passwords_refused(bad):
    with pytest.raises(ValidationError):
        TypeAdapter(NewPassword).validate_python(bad)


@pytest.mark.parametrize("good", ["Mvua-nyingi-2026", "correct horse battery"])
def test_reasonable_passwords_accepted(good):
    assert TypeAdapter(NewPassword).validate_python(good) == good


def test_email_normalised():
    assert TypeAdapter(Email).validate_python("  Amina@Savanna.Example ") == "amina@savanna.example"


@pytest.mark.parametrize("value", ["=1+1", "+1", "-1", "@SUM(A1)", "\tx"])
def test_csv_formulas_neutralised(value):
    assert csv_safe(value) == "'" + value


def test_logs_are_redacted():
    event = _redact(None, "", {"event": "x", "password": "p", "refresh_token": "t", "status_code": 200})
    assert event == {
        "event": "x",
        "password": "[redacted]",
        "refresh_token": "[redacted]",
        "status_code": 200,
    }


def test_cursor():
    from datetime import UTC, datetime

    now, id_ = datetime.now(UTC), uuid4()
    assert decode(encode(now, id_)) == (now, id_)
    for bad in ("x", "e30=", "!!!"):
        with pytest.raises(Unprocessable):
            decode(bad)


def test_a_line_of_the_log_is_written_in_one_piece():
    """Several processes write to the same output. Under load one line in fourteen was glued to the next."""
    code = (
        "import sys, structlog\nfrom app.core.logging import configure_logging\n"
        "class Out:\n    def write(self, s): sys.stderr.write(repr(s) + chr(10))\n    def flush(self): pass\n"
        "out = sys.stdout\nsys.stdout = Out()\nconfigure_logging('INFO')\nstructlog.get_logger().info('hello')\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    lines = done.stderr.strip().splitlines()
    assert len(lines) == 1 and lines[0].endswith("\\n'") and "hello" in lines[0]
