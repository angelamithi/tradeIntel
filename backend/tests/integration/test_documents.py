"""Uploaded documents: what is accepted, who can open them, and what happens to harmful files."""

import base64
import io
import socket
import struct
import threading
from uuid import UUID, uuid4

import pytest
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, TextStringObject

from app.core.config import get_settings
from app.core.db import uow
from app.domains.documents import service
from app.integrations import scanner
from app.workers import outbox
from tests.integration.test_purchasing import WHY, Trade, refused
from tests.integration.test_research import jpeg


def pdf(change=None, **write):
    w = PdfWriter()
    w.add_blank_page(200, 200)
    if change:
        change(w)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def action(kind):
    def change(w):
        a = DictionaryObject({NameObject("/S"): NameObject(kind), NameObject("/JS"): TextStringObject("x")})
        if kind != "/JavaScript":
            del a["/JS"]
        w._root_object[NameObject("/OpenAction")] = w._add_object(a)

    return change


@pytest.fixture
def t():
    return Trade()


def upload(t, owner, owner_id, raw, api=None, status=201, id_=None, **extra):
    body = {
        "id": id_ or str(uuid4()), "owner": owner, "owner_id": owner_id, "kind": "invoice", "title": "Invoice 77",
        "content": base64.b64encode(raw).decode(), **extra,
    }  # fmt: skip
    return t.ok((api or t.buyer).post("/documents", body), status)


def check(t, d):
    service.check_document(t.world.tenant_id, UUID(d["id"]))


def status(t, owner, owner_id):
    return t.ok(t.buyer.get("/documents", params={"owner": owner, "owner_id": owner_id}))


class FakeClam(threading.Thread):
    """Speaks the INSTREAM protocol. Finds whatever contains the word BADWORD."""

    def __init__(self, answer=None):
        super().__init__(daemon=True)
        self.answer, self.got = answer, []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.address = f"127.0.0.1:{self.server.getsockname()[1]}"

    def run(self):
        while True:
            try:
                c, _ = self.server.accept()
            except OSError:
                return
            f = c.makefile("rb")
            assert f.read(10) == b"zINSTREAM\0"
            data = b""
            while size := struct.unpack(">I", f.read(4))[0]:
                data += f.read(size)
            self.got.append(data)
            bad = b"BADWORD" in data
            c.sendall(self.answer or (b"stream: Test.Virus FOUND\0" if bad else b"stream: OK\0"))
            c.close()


@pytest.fixture
def clam(monkeypatch):
    fake = FakeClam()
    fake.start()
    monkeypatch.setattr(get_settings(), "clamav_address", fake.address)
    yield fake
    fake.server.close()


def test_pdf_stays_closed_until_it_was_checked(t, clam):
    order = t.approved()
    raw = pdf()
    d = upload(t, "order", order["id"], raw)
    assert d["status"] == "checking"
    url = f"/documents/{d['id']}/content"
    assert t.buyer.get(url).json()["code"] == "document_checking"
    while outbox.relay_once(50):
        pass
    assert status(t, "order", order["id"])[0]["status"] == "clean"
    assert raw in clam.got
    r = t.buyer.get(url)
    assert r.content == raw
    assert r.headers["content-disposition"] == 'attachment; filename="Invoice 77.pdf"'
    assert (
        "sandbox" in r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"
    )


def test_malware_is_blocked_and_not_kept(t, clam):
    d = upload(t, "supplier", t.vendor["id"], pdf() + b"\n%BADWORD\n")
    check(t, d)
    (row,) = status(t, "supplier", t.vendor["id"])
    assert (row["status"], row["finding"], row["byte_size"]) == ("blocked", "malware", 0)
    assert t.buyer.get(f"/documents/{d['id']}/content").json()["code"] == "document_blocked"
    with uow("app", tenant_id=t.world.tenant_id) as db:
        from app.domains.documents.models import DocumentBlob
        from app.domains.tenancy.models import UsageCounter

        assert db.query(DocumentBlob).count() == 0
        assert db.get_one(UsageCounter, (t.world.tenant_id, "photo_bytes")).value == 0
    trail = t.owner.get("/audit-events", params={"action": "document.blocked"}).json()["items"]
    assert trail[0]["changes"] == {"finding": "malware"}


@pytest.mark.parametrize(
    ("raw", "finding"),
    [
        (pdf(action("/JavaScript")), "script"),
        (pdf(action("/Launch")), "starts_programs"),
        (pdf(lambda w: w.add_attachment("run.exe", b"MZ")), "embedded_file"),
        (pdf(lambda w: w.encrypt("secret")), "encrypted"),
        (b"%PDF-1.7\n" + b"garbage " * 50, "damaged"),
        (pdf(), "clean"),
    ],
    ids=["script", "launch", "attachment", "encrypted", "damaged", "clean"],
)
def test_active_content(raw, finding):
    assert scanner.active_content(raw) == finding


def test_hidden_in_a_compressed_object_stream():
    """A search for text in the file would miss this one."""
    w = PdfWriter(clone_from=io.BytesIO(pdf(action("/JavaScript"))))
    w.compress_identical_objects()
    out = io.BytesIO()
    w.write(out)
    raw = out.getvalue().replace(b"/JavaScript", b"/Java#53cript").replace(b"/JS", b"/J#53")
    assert b"/JavaScript" not in raw and scanner.active_content(raw) == "script"


@pytest.mark.parametrize(
    "answer", [b"stream: OK FOUND? maybe\0", b"INSTREAM size limit exceeded. ERROR\0", b"\0"]
)
def test_unclear_scanner_answers_keep_the_file_closed(t, monkeypatch, answer):
    fake = FakeClam(answer)
    fake.start()
    monkeypatch.setattr(get_settings(), "clamav_address", fake.address)
    d = upload(t, "supplier", t.vendor["id"], pdf())
    with pytest.raises(scanner.ScannerUnavailable):
        check(t, d)
    fake.server.close()
    with pytest.raises(scanner.ScannerUnavailable):  # Nobody answers at all
        check(t, d)
    assert status(t, "supplier", t.vendor["id"])[0]["status"] == "checking"


def test_without_a_scanner(t, monkeypatch):
    d = upload(t, "supplier", t.vendor["id"], pdf())
    check(t, d)
    assert status(t, "supplier", t.vendor["id"])[0]["status"] == "unscanned"
    monkeypatch.setattr(get_settings(), "env", "production")
    assert upload(t, "supplier", t.vendor["id"], pdf(), status=409)["code"] == "scanner_missing"
    assert upload(t, "supplier", t.vendor["id"], jpeg())["status"] == "clean"


def test_pictures_are_drawn_again(t):
    d = upload(t, "product", t.variant["id"], jpeg(exif=True), api=t.owner, title='../../"evil\r\nX: 1".pdf')
    r = t.owner.get(f"/documents/{d['id']}/content")
    assert r.headers["content-type"] == "image/jpeg" and b"SECRET" not in r.content
    assert r.headers["content-disposition"] == 'attachment; filename="evilX 1.pdf.jpg"'
    assert "x" not in r.headers


def test_what_is_refused(t):
    v = t.vendor["id"]
    for raw in (b"MZ" + b"\0" * 100, b"<html><script>alert(1)</script></html>", b"PK\x03\x04" + b"0" * 50):
        assert upload(t, "supplier", v, raw, status=422)["code"] == "unsupported_file"
    assert (
        upload(t, "supplier", v, b"%PDF-" + b"0" * (5 * 1024 * 1024), status=422)["code"] == "file_too_large"
    )
    assert t.buyer.post("/documents", {"content": "x" * 9_000_000}).status_code == 413
    body = {
        "id": str(uuid4()),
        "owner": "supplier",
        "owner_id": v,
        "kind": "invoice",
        "title": "xx",
        "content": "%%%",
    }
    r = t.buyer.post("/documents", body)
    assert r.status_code == 422 and "%%%" not in r.text


def test_repeated_upload_and_removal(t):
    v, id_, raw = t.vendor["id"], str(uuid4()), jpeg()
    first = upload(t, "supplier", v, raw, id_=id_)
    assert upload(t, "supplier", v, raw, id_=id_) == first
    assert upload(t, "supplier", v, jpeg(color=(1, 2, 3)), id_=id_, status=409)["code"] == "document_conflict"
    t.ok(t.buyer.post(f"/documents/{id_}/remove", WHY), 204)
    assert status(t, "supplier", v) == []


def test_papers_behind_a_landed_cost_stay(t):
    order = t.approved()
    s = t.arrive(t.shipment([(order, "100", None)]))
    t.receive(order, "100", shipment_id=s["id"])
    d = upload(t, "shipment", s["id"], jpeg())
    landed = t.submit(s)
    # From the moment somebody else has to judge the figures, not only after approval.
    refused(t.buyer.post(f"/documents/{d['id']}/remove", WHY), "document_fixed")
    t.ok(t.books.post(f"/landed-costs/{landed['id']}/approve"))
    refused(t.buyer.post(f"/documents/{d['id']}/remove", WHY), "document_fixed")


def test_number_of_files_is_limited(t, monkeypatch):
    monkeypatch.setattr(service, "PER_OWNER", 1)
    upload(t, "supplier", t.vendor["id"], jpeg())
    again = upload(t, "supplier", t.vendor["id"], jpeg(color=(9, 9, 9)), status=409)
    assert again["code"] == "too_many_documents"


def test_who_can_open_what(t):
    order = t.approved()
    d = upload(t, "order", order["id"], jpeg())
    url = f"/documents/{d['id']}/content"
    assert t.books.get(url).status_code == 200
    assert t.books.post(f"/documents/{d['id']}/remove", WHY).status_code == 404  # Only bills of expenses
    query = {"owner": "order", "owner_id": order["id"]}
    for api in (t.store, t.marketer):  # Papers show prices
        assert api.get(url).status_code == 404
        assert api.get("/documents", params=query).status_code == 403
    upload(t, "order", order["id"], jpeg(), api=t.store, status=403)
    # Whoever sees the catalogue sees the papers of products, and nothing else.
    p = upload(t, "product", t.variant["id"], jpeg())
    assert t.marketer.get(f"/documents/{p['id']}/content").status_code == 200
    upload(t, "product", t.variant["id"], jpeg(), api=t.marketer, status=403)
    other = Trade()
    assert other.owner.get(url).status_code == 404
    assert other.owner.post(f"/documents/{d['id']}/remove", WHY).status_code == 404
    assert other.owner.get("/documents", params=query).status_code == 404
    for owner, id_ in (("order", order["id"]), ("supplier", t.vendor["id"]), ("product", t.variant["id"])):
        upload(other, owner, id_, jpeg(), api=other.owner, status=404)
