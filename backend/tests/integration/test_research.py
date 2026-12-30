"""Phase 2: catalogue, customers, surveys, offline submission, review, photos and retention."""

import io
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy import text

from app.core.db import uow
from tests.integration.helpers import Api, World, make_world, platform_admin, unique


class Lab:
    """A tenant with a small catalogue, a marketer and a supervisor."""

    def __init__(self) -> None:
        self.world: World = make_world()
        self.owner = self.world.owner()
        self.marketer_email = self.world.member("field_marketer", mfa=False)
        self.marketer = self.world.api(self.marketer_email)
        self.supervisor_email = self.world.member("research_supervisor", mfa=False)
        self.supervisor = self.world.api(self.supervisor_email)
        cats = self.ok(self.owner.post("/categories/starter"))
        self.category = next(c for c in cats if c["name"].startswith("Microfibre"))
        self.product = self.ok(
            self.owner.post("/products", {"category_id": self.category["id"], "name": "Cloth"}), 201
        )
        self.variant = self.make_variant("MF-1")

    @staticmethod
    def ok(r, status=200):
        assert r.status_code == status, r.text
        return r.json() if r.content else None

    def make_variant(self, sku, **extra):
        body = {
            "name": sku, "sku": sku, "base_unit_code": "piece",
            "attributes": {"gsm": 300, "length_cm": 40, "width_cm": 40},
            "packs": [{"unit_code": "carton", "factor": "200"}], **extra,
        }  # fmt: skip
        return self.ok(self.owner.post(f"/products/{self.product['id']}/variants", body), 201)

    def customer(self, api=None, **extra):
        body = {"name": unique("Shop"), "business_type": "retailer", "town": "Nairobi", **extra}
        return self.ok((api or self.marketer).post("/customers", body), 201)

    def observation(self, **extra):
        return {
            "category_id": self.category["id"], "variant_id": self.variant["id"], "currency": "KES",
            "tax_basis": "included", "price_level": "retail", "unit_code": "piece", "buying_price": "50", **extra,
        }  # fmt: skip

    def survey(self, api=None, **extra):
        me = (api or self.marketer).me()
        body = {
            "id": str(uuid4()), "tenant_id": str(self.world.tenant_id), "user_id": me["user"]["id"],
            "schema_version": 1, "revision": 1, "source": "web",
            "visited_at": datetime.now(UTC).isoformat(), "observations": [self.observation()], **extra,
        }  # fmt: skip
        if "customer_id" not in body and "new_customer" not in body:
            body["customer_id"] = self.customer(api)["id"]
        return body

    def submit(self, api=None, **extra):
        body = self.survey(api, **extra)
        return body, self.ok((api or self.marketer).post("/surveys/submit", body))

    def approve(self, survey_id, revision=1):
        return self.ok(self.supervisor.post(f"/surveys/{survey_id}/approve", {"revision": revision}))


@pytest.fixture
def lab() -> Lab:
    return Lab()


def jpeg(size=(800, 600), color=(20, 120, 110), exif=False) -> bytes:
    image, out = Image.new("RGB", size, color), io.BytesIO()
    kwargs = {}
    if exif:
        data = Image.Exif()
        data[0x010E] = "SECRET-DESCRIPTION"
        data.get_ifd(0x8825)[1] = "S"
        data.get_ifd(0x8825)[2] = (1.0, 17.0, 11.0)
        kwargs["exif"] = data
    image.save(out, "JPEG", **kwargs)
    return out.getvalue()


def put_photo(api, survey_id, raw, photo_id=None):
    url = f"/surveys/{survey_id}/photos/{photo_id or uuid4()}"
    return api.request("PUT", url, content=raw, headers={"Content-Type": "application/octet-stream"})


# --- Catalogue ---


def test_attributes_are_checked_against_the_category(lab):
    url = f"/products/{lab.product['id']}/variants"
    body = {
        "name": "x2",
        "sku": "BAD-1",
        "base_unit_code": "piece",
        "attributes": {"gsm": "heavy", "colour": "red"},
    }
    r = lab.owner.post(url, body)
    assert r.status_code == 422
    assert {e["field"] for e in r.json()["errors"]} == {
        "attributes.gsm", "attributes.colour", "attributes.length_cm", "attributes.width_cm",
    }  # fmt: skip


def test_sku_and_barcode_are_unique_per_tenant_only(lab):
    url = f"/products/{lab.product['id']}/variants"
    base = {"name": "x2", "base_unit_code": "piece", "attributes": {"gsm": 1, "length_cm": 1, "width_cm": 1}}
    lab.make_variant("BC-1", barcodes=["6161234567890"])
    assert lab.owner.post(url, {**base, "sku": "bc-1"}).json()["code"] == "duplicate_sku"
    r = lab.owner.post(url, {**base, "sku": "BC-2", "barcodes": ["6161234567890"]})
    assert r.json()["code"] == "duplicate_barcode"
    found = lab.marketer.get("/variants", params={"barcode": "6161234567890"}).json()
    assert [v["sku"] for v in found] == ["BC-1"]
    other = Lab()
    other.make_variant("BC-1", barcodes=["6161234567890"])


def test_variant_edit_keeps_the_base_unit(lab):
    v = lab.variant
    body = {k: v[k] for k in ("name", "sku", "attributes", "packs", "version")} | {"base_unit_code": "kg"}
    assert lab.owner.put(f"/variants/{v['id']}", body).json()["code"] == "base_unit_fixed"
    body |= {
        "base_unit_code": "piece",
        "name": "Renamed",
        "packs": [{"unit_code": "carton", "factor": "240"}],
    }
    assert lab.ok(lab.owner.put(f"/variants/{v['id']}", body))["packs"][0]["factor"] == "240.000000"
    assert lab.owner.put(f"/variants/{v['id']}", body).json()["code"] == "stale_version"


def test_marketer_cannot_edit_the_catalogue(lab):
    assert lab.marketer.post("/categories", {"name": "Mine"}).status_code == 403
    assert lab.marketer.get("/categories").status_code == 200


# --- Customers and visibility ---


def test_marketer_sees_only_own_and_assigned_customers(lab):
    mine = lab.customer()
    nakuru = lab.customer(lab.owner, town="Nakuru")
    named = lab.customer(lab.owner, town="Eldoret")
    member = str(lab.world.membership_id(lab.marketer_email))
    names = lambda: {c["id"] for c in lab.marketer.get("/customers").json()["items"]}  # noqa: E731
    assert names() == {mine["id"]}
    assert lab.marketer.get(f"/customers/{nakuru['id']}").status_code == 404
    by_town = lab.ok(lab.owner.post("/assignments", {"membership_id": member, "town": "NAKURU"}), 201)
    lab.ok(lab.owner.post("/assignments", {"membership_id": member, "customer_id": named["id"]}), 201)
    assert names() == {mine["id"], nakuru["id"], named["id"]}
    lab.ok(lab.owner.post(f"/assignments/{by_town['id']}/end"), 204)
    assert names() == {mine["id"], named["id"]}
    assert (
        lab.marketer.patch(f"/customers/{nakuru['id']}", {"name": "Hijack", "version": 1}).status_code == 404
    )


def test_similar_customers_are_pointed_out(lab):
    lab.customer(lab.owner, name="Jirani Hardware Stores", town="Thika")
    body = {"name": "Jirani Hardware Store", "business_type": "hardware_store", "town": "thika"}
    r = lab.marketer.post("/customers", body)
    assert (r.status_code, r.json()["code"]) == (409, "similar_customer")
    assert set(r.json()["similar"][0]) == {"id", "name", "town"}
    lab.ok(lab.marketer.post("/customers", {**body, "confirm_similar": True}), 201)
    assert lab.marketer.post("/customers", {**body, "town": "Kitale"}).status_code == 201


def test_contacts_need_notice_and_reject_anything_extra(lab):
    base = {"name": "Shop", "business_type": "retailer", "town": "Nyeri"}
    person = {"name": "Mama Njeri", "phone": "0712 345678", "notice_given": True}
    for bad in (
        {**person, "notice_given": False},
        {**person, "email": "x@y.example"},
        {**person, "national_id": "12345678"},
        {"notice_given": True},
    ):
        assert lab.marketer.post("/customers", {**base, "contacts": [bad]}).status_code == 422
    assert (
        lab.marketer.post("/customers", {**base, "contacts": [{**person, "phone": "0712"}]}).status_code
        == 422
    )
    created = lab.ok(lab.marketer.post("/customers", {**base, "contacts": [person]}), 201)
    assert created["contacts"][0]["phone"] == "+254712345678"


def test_auditor_sees_customers_without_people(lab):
    lab.customer(contacts=[{"name": "Mama Njeri", "phone": "0712345678", "notice_given": True}])
    text_ = lab.world.api(lab.world.member("auditor")).get("/customers").text
    assert "Njeri" not in text_ and "254712" not in text_
    trail = lab.owner.get("/audit-events").text
    assert "Njeri" not in trail and "712345678" not in trail


def test_location_needs_agreement(lab):
    where = {"latitude": "-1.28640", "longitude": "36.81720"}
    base = {"name": "Shop", "business_type": "retailer", "town": "Nyeri"}
    assert (
        lab.marketer.post("/customers", {**base, "location": {**where, "agreed": False}}).status_code == 422
    )
    c = lab.ok(lab.marketer.post("/customers", {**base, "location": {**where, "agreed": True}}), 201)
    assert c["latitude"] == "-1.28640"
    r = lab.marketer.patch(f"/customers/{c['id']}", {"location": None, "version": 1})
    assert lab.ok(r)["latitude"] is None


def test_branch_scoped_supervisor(lab):
    nbo = lab.ok(lab.owner.post("/branches", {"code": "NBO", "name": "Nairobi"}), 201)["id"]
    msa = lab.ok(lab.owner.post("/branches", {"code": "MSA", "name": "Mombasa"}), 201)["id"]
    here, there = lab.customer(branch_id=nbo), lab.customer(branch_id=msa)
    a, _ = lab.submit(customer_id=here["id"])
    b, _ = lab.submit(customer_id=there["id"])
    lead = lab.world.api(lab.world.member("research_supervisor", branch=nbo, mfa=False))
    assert [s["id"] for s in lead.get("/surveys").json()["items"]] == [a["id"]]
    assert [c["id"] for c in lead.get("/customers").json()["items"]] == [here["id"]]
    assert lead.post(f"/surveys/{b['id']}/approve", {"revision": 1}).status_code == 404
    lab.ok(lead.post(f"/surveys/{a['id']}/approve", {"revision": 1}))


# --- Submission from a device ---


def test_repeated_submission_is_accepted_once(lab):
    body, first = lab.submit()
    again = lab.ok(lab.marketer.post("/surveys/submit", body))
    assert (first["accepted_now"], again["accepted_now"]) == (True, False)
    detail = lab.ok(lab.marketer.get(f"/surveys/{body['id']}"))
    assert len(detail["observations"]) == len(detail["history"]) == 1


def test_parallel_submission_is_accepted_once(lab):
    new = {"id": str(uuid4()), "name": "Field shop", "business_type": "retailer", "town": "Kisii"}
    body = lab.survey(new_customer=new, follow_up={"due_on": "2030-01-01", "note": "Call"})
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda _: lab.marketer.post("/surveys/submit", body), range(6)))
    assert {r.status_code for r in results} == {200}
    assert sum(r.json()["accepted_now"] for r in results) == 1
    with uow("app", tenant_id=lab.world.tenant_id) as db:
        counts = db.execute(
            text(
                "SELECT (SELECT count(*) FROM surveys), (SELECT count(*) FROM observations), "
                "(SELECT count(*) FROM customers), (SELECT count(*) FROM followups)"
            )
        ).one()
    assert tuple(counts) == (1, 1, 1, 1)


def test_changed_content_with_the_same_revision_is_a_conflict(lab):
    body, _ = lab.submit()
    body["notes"] = "Edited on another device"
    assert lab.marketer.post("/surveys/submit", body).json()["code"] == "revision_conflict"


def test_draft_is_bound_to_person_and_organisation(lab):
    body = lab.survey()
    colleague = lab.world.api(lab.world.member("field_marketer", mfa=False))
    assert colleague.post("/surveys/submit", body).json()["code"] == "wrong_user"
    other = make_world()
    assert other.owner().post("/surveys/submit", body).json()["code"] == "wrong_tenant"
    # Claiming to be the other person or tenant does not help either.
    forged = {**body, "tenant_id": str(other.tenant_id), "user_id": str(other.owner_id)}
    assert other.owner().post("/surveys/submit", forged).json()["code"] == "customer_not_found"


def test_revoked_marketer_cannot_sync(lab):
    body = lab.survey()
    member = lab.world.membership_id(lab.marketer_email)
    lab.owner.post(f"/memberships/{member}/suspend", {"reason": "Left the team"})
    r = lab.marketer.post("/surveys/submit", body)
    assert (r.status_code, r.json()["code"]) == (403, "not_a_member")
    assert lab.owner.get("/surveys").json()["items"] == []


def test_unassigned_customer_cannot_be_surveyed(lab):
    foreign = lab.customer(lab.owner, town="Lodwar")
    r = lab.marketer.post("/surveys/submit", lab.survey(customer_id=foreign["id"]))
    assert (r.status_code, r.json()["code"]) == (404, "customer_not_found")


def test_colleague_cannot_take_over_a_survey_id(lab):
    body, _ = lab.submit()
    email = lab.world.member("field_marketer", mfa=False)
    colleague = lab.world.api(email)
    stolen = lab.survey(colleague, id=body["id"])
    assert colleague.post("/surveys/submit", stolen).status_code == 404
    assert colleague.get(f"/surveys/{body['id']}").status_code == 404


@pytest.mark.parametrize(
    "change",
    [
        {"visited_at": "2020-01-01T00:00:00Z"},
        {"visited_at": (datetime.now(UTC) + timedelta(days=2)).isoformat()},
        {"visited_at": "2026-12-01T10:00:00"},
        {"observations": []},
        {"schema_version": 2},
        {"revision": 2},
    ],
)
def test_invalid_submissions(lab, change):
    assert lab.marketer.post("/surveys/submit", lab.survey(**change)).status_code in (409, 422)


# --- Normalisation ---


def only(lab, body):
    return lab.ok(lab.marketer.get(f"/surveys/{body['id']}"))["observations"][0]


def test_carton_price_is_normalised_with_the_catalogue(lab):
    body, _ = lab.submit(observations=[lab.observation(unit_code="carton", buying_price="8000")])
    o = only(lab, body)
    assert (o["units_per_pack"], o["normal_buying_price"]) == ("200.000000", "40.000000")


def test_observed_pack_size_wins_and_is_flagged(lab):
    item = lab.observation(unit_code="carton", buying_price="9000", units_per_pack="180")
    body, out = lab.submit(observations=[item])
    assert out["flags"] == ["pack_size_differs"]
    assert only(lab, body)["normal_buying_price"] == "50.000000"


def test_unknown_pack_size_must_be_given(lab):
    r = lab.marketer.post("/surveys/submit", lab.survey(observations=[lab.observation(unit_code="bale")]))
    assert r.json()["code"] == "pack_size_required"


def test_physical_units_convert_exactly(lab):
    lab.variant = lab.make_variant("KG-1", base_unit_code="kg", packs=[])
    body, _ = lab.submit(observations=[lab.observation(unit_code="g", buying_price="0.35")])
    assert only(lab, body)["normal_buying_price"] == "350.000000"


def test_rounding_is_half_up_not_float(lab):
    item = lab.observation(unit_code="carton", units_per_pack="3", buying_price="0.0001")
    body, _ = lab.submit(observations=[item])
    assert only(lab, body)["normal_buying_price"] == "0.000033"
    item = lab.observation(unit_code="carton", units_per_pack="8", buying_price="0.0001")
    body, _ = lab.submit(observations=[item])
    assert only(lab, body)["normal_buying_price"] == "0.000013"


def test_exchange_rate_is_the_one_of_the_visit_and_never_invented(lab):
    item = lab.observation(currency="USD", buying_price="2")
    body, out = lab.submit(observations=[item])
    assert out["flags"] == ["no_exchange_rate"] and only(lab, body)["normal_buying_price"] is None
    today = datetime.now(UTC).date()
    for days, rate in ((10, "100"), (0, "150")):
        day = str(today - timedelta(days=days))
        lab.ok(
            lab.owner.post(
                "/exchange-rates", {"currency": "USD", "rate": rate, "effective_on": day, "source": "Test"}
            ),
            201,
        )
    visited = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    body, _ = lab.submit(observations=[item], visited_at=visited)
    assert only(lab, body)["normal_buying_price"] == "200.000000"


def test_catalogue_edits_do_not_change_recorded_prices(lab):
    body, _ = lab.submit(observations=[lab.observation(unit_code="carton", buying_price="8000")])
    v = lab.variant
    edit = {k: v[k] for k in ("name", "sku", "attributes", "version", "base_unit_code")}
    lab.ok(
        lab.owner.put(f"/variants/{v['id']}", edit | {"packs": [{"unit_code": "carton", "factor": "100"}]})
    )
    assert only(lab, body)["normal_buying_price"] == "40.000000"


def test_hints_for_the_reviewer(lab):
    for price in ("50", "52", "48"):
        body, out = lab.submit(observations=[lab.observation(buying_price=price)])
        assert out["flags"] == []
        lab.approve(body["id"])
    shop = lab.customer()["id"]
    _, out = lab.submit(customer_id=shop, observations=[lab.observation(buying_price="500")])
    assert out["flags"] == ["unusual_price"]
    _, out = lab.submit(
        customer_id=shop, observations=[lab.observation(buying_price="51", selling_price="40")]
    )
    assert out["flags"] == ["repeat_observation", "selling_below_buying"]


# --- Review ---


def test_review_and_correction(lab):
    body, _ = lab.submit()
    url = f"/surveys/{body['id']}"
    assert lab.marketer.post(f"{url}/approve", {"revision": 1}).status_code == 403
    assert lab.supervisor.post(f"{url}/reject", {"revision": 1, "reason": ""}).status_code == 422
    rejected = lab.ok(lab.supervisor.post(f"{url}/reject", {"revision": 1, "reason": "Price per carton?"}))
    assert rejected["status"] == "rejected"
    assert lab.marketer.get(url).json()["rejection_reason"] == "Price per carton?"

    fixed = {**body, "revision": 2, "observations": [lab.observation(buying_price="55")]}
    assert (
        lab.marketer.post("/surveys/submit", {**fixed, "revision": 3}).json()["code"] == "revision_conflict"
    )
    lab.ok(lab.marketer.post("/surveys/submit", fixed))
    assert lab.supervisor.post(f"{url}/approve", {"revision": 1}).json()["code"] == "revision_conflict"
    done = lab.approve(body["id"], 2)
    assert [h["to_status"] for h in done["history"]] == ["submitted", "rejected", "submitted", "approved"]
    assert [o["buying_price"] for o in done["observations"]] == ["55.0000"]
    with uow("app", tenant_id=lab.world.tenant_id) as db:
        rows = db.execute(
            text("SELECT buying_price::text, superseded_at IS NULL FROM observations ORDER BY revision")
        ).all()
    assert rows == [("50.0000", False), ("55.0000", True)], "the first figures must be kept"
    assert (
        lab.marketer.post("/surveys/submit", {**fixed, "revision": 3}).json()["code"] == "revision_conflict"
    )


def test_nobody_reviews_their_own_survey(lab):
    body, _ = lab.submit(lab.supervisor)
    r = lab.supervisor.post(f"/surveys/{body['id']}/approve", {"revision": 1})
    assert (r.status_code, r.json()["code"]) == (403, "self_approval")
    lab.ok(lab.owner.post(f"/surveys/{body['id']}/approve", {"revision": 1}))


def test_parallel_review_has_one_result(lab):
    body, _ = lab.submit()
    url = f"/surveys/{body['id']}"
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(lab.supervisor.post, f"{url}/approve", {"revision": 1})
        b = pool.submit(lab.owner.post, f"{url}/reject", {"revision": 1, "reason": "Not plausible"})
        assert sorted((a.result().status_code, b.result().status_code)) == [200, 409]


def test_recorded_prices_and_history_cannot_be_rewritten(lab):
    from sqlalchemy.exc import DBAPIError

    lab.submit()
    for sql in (
        "UPDATE observations SET buying_price = 1",
        "DELETE FROM observations",
        "UPDATE approval_events SET reason = 'x'",
        "DELETE FROM approval_events",
    ):
        with (
            pytest.raises(DBAPIError, match="permission denied"),
            uow("app", tenant_id=lab.world.tenant_id) as db,
        ):
            db.execute(text(sql))


def test_only_approved_prices_count(lab):
    ids = [lab.submit(observations=[lab.observation(buying_price=p)])[0]["id"] for p in ("40", "50", "90")]
    params = {"variant_id": lab.variant["id"]}
    assert lab.supervisor.get("/prices/summary", params=params).json() == []
    lab.approve(ids[0])
    lab.approve(ids[1])
    lab.supervisor.post(f"/surveys/{ids[2]}/reject", {"revision": 1, "reason": "Wrong product"})
    (row,) = lab.supervisor.get("/prices/summary", params=params).json()
    assert (row["observations"], row["businesses"]) == (2, 2)
    assert (row["lowest"], row["median"], row["highest"]) == ("40.000000", "40.000000", "50.000000")
    assert len(lab.supervisor.get("/prices", params=params).json()["items"]) == 2
    assert lab.marketer.get("/prices", params=params).status_code == 403


def test_marketer_activity(lab):
    body, _ = lab.submit(follow_up={"due_on": "2026-01-01", "note": "Visit again"})
    lab.approve(body["id"])
    lab.submit()
    (row,) = lab.supervisor.get("/research/marketers").json()
    assert (row["submitted"], row["approved"], row["open_follow_ups"], row["overdue_follow_ups"]) == (
        2,
        1,
        1,
        1,
    )
    (follow_up,) = lab.marketer.get("/follow-ups").json()
    lab.ok(lab.marketer.post(f"/follow-ups/{follow_up['id']}/finish", {"outcome": "Ordered samples"}), 204)
    assert lab.marketer.get("/follow-ups").json() == []


def test_field_data_has_no_personal_data(lab):
    lab.customer(contacts=[{"name": "Mama Njeri", "phone": "0712345678", "notice_given": True}])
    lab.customer(lab.owner, name="Not mine", town="Garissa")
    r = lab.marketer.get("/field-data")
    data = lab.ok(r)
    assert len(data["customers"]) == 1 and set(data["customers"][0]) == {"id", "name", "town", "area"}
    assert "Njeri" not in r.text and "712345678" not in r.text and "latitude" not in r.text
    assert data["variants"][0]["units"] == ["piece", "carton"]


# --- Photos ---


def test_photo_is_cleaned_and_private(lab):
    body, _ = lab.submit()
    raw = jpeg((3000, 2000), exif=True)
    assert b"SECRET-DESCRIPTION" in raw
    photo = lab.ok(put_photo(lab.marketer, body["id"], raw))
    assert (photo["width"], photo["height"]) == (1600, 1067)
    url = f"/photos/{photo['id']}"
    r = lab.supervisor.get(url)
    assert r.headers["content-type"] == "image/jpeg" and r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(r.content)) as stored:
        assert not stored.getexif() and stored.info.get("comment") is None
    assert b"SECRET" not in r.content
    assert len(lab.supervisor.get(url, params={"size": "thumbnail"}).content) < len(r.content)
    colleague = lab.world.api(lab.world.member("field_marketer", mfa=False))
    assert colleague.get(url).status_code == 404
    assert make_world().owner().get(url).status_code == 404
    assert Api().get(url).status_code == 401


def test_photo_upload_can_be_repeated(lab):
    body, _ = lab.submit()
    photo_id, raw = str(uuid4()), jpeg()
    first = lab.ok(put_photo(lab.marketer, body["id"], raw, photo_id))
    assert lab.ok(put_photo(lab.marketer, body["id"], raw, photo_id)) == first
    assert (
        put_photo(lab.marketer, body["id"], jpeg(color=(1, 2, 3)), photo_id).json()["code"]
        == "photo_conflict"
    )


def _tiff() -> bytes:
    """Refusing TIFF also keeps us clear of CVE-2026-137940 in Pillow, which needs a crafted one."""
    out = io.BytesIO()
    Image.new("I", (32, 32), -2147483648).save(out, "TIFF")
    return out.getvalue()


def _bomb() -> bytes:
    out = io.BytesIO()
    Image.new("1", (20_000, 20_000)).save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>",
        b"\xff\xd8\xff\xe0 not really a jpeg",
        b"GIF89a" + b"\x00" * 100,
        b"%PDF-1.7 /JavaScript",
        jpeg()[:900],
        _bomb(),
        _tiff(),
    ],
    ids=["empty", "svg", "fake", "gif", "pdf", "cut", "bomb", "tiff"],
)
def test_bad_files_are_refused(lab, raw):
    body, _ = lab.submit()
    r = put_photo(lab.marketer, body["id"], raw)
    assert r.status_code == 422, r.text
    assert lab.marketer.get(f"/surveys/{body['id']}").json()["photos"] == []


def test_photo_size_and_type_limits(lab):
    body, _ = lab.submit()
    assert put_photo(lab.marketer, body["id"], b"x" * (9 * 1024 * 1024)).status_code == 413
    # The larger limit applies to photos only.
    assert lab.marketer.post("/surveys/submit", {"x": "y" * (2 * 1024 * 1024)}).status_code == 413


def test_photo_count_ownership_and_state(lab):
    body, _ = lab.submit()
    ids = [lab.ok(put_photo(lab.marketer, body["id"], jpeg(color=(i, i, i))))["id"] for i in range(6)]
    assert put_photo(lab.marketer, body["id"], jpeg()).json()["code"] == "too_many_photos"
    assert put_photo(lab.supervisor, body["id"], jpeg()).status_code == 404
    lab.ok(lab.marketer.request("DELETE", f"/surveys/{body['id']}/photos/{ids[0]}"), 204)
    lab.approve(body["id"])
    assert put_photo(lab.marketer, body["id"], jpeg()).json()["code"] == "invalid_transition"
    r = lab.marketer.request("DELETE", f"/surveys/{body['id']}/photos/{ids[1]}")
    assert r.json()["code"] == "invalid_transition"


def photo_bytes(lab):
    with uow("app", tenant_id=lab.world.tenant_id) as db:
        return db.execute(
            text(
                "SELECT coalesce((SELECT value FROM usage_counters WHERE metric = 'photo_bytes'), 0), "
                "(SELECT coalesce(sum(octet_length(content) + octet_length(thumbnail)), 0) FROM attachment_blobs)"
            )
        ).one()


def test_photo_quota_and_usage(lab):
    body, _ = lab.submit()
    photo = lab.ok(put_photo(lab.marketer, body["id"], jpeg()))
    used, stored = photo_bytes(lab)
    assert used == stored > 0
    with uow("platform") as db:
        db.execute(
            text("UPDATE subscriptions SET photo_quota_mb = 0 WHERE tenant_id = :t"),
            {"t": lab.world.tenant_id},
        )
    assert put_photo(lab.marketer, body["id"], jpeg()).json()["code"] == "photo_quota_reached"
    assert photo_bytes(lab) == (used, stored)
    lab.marketer.request("DELETE", f"/surveys/{body['id']}/photos/{photo['id']}")
    assert tuple(photo_bytes(lab)) == (0, 0)


# --- Privacy ---


def test_retention_job(lab):
    from app.workers.celery_app import retention

    person = {"name": "Mama Njeri", "phone": "0712345678", "notice_given": True}
    where = {"latitude": "-1.28640", "longitude": "36.81720", "agreed": True}
    old, fresh = (
        lab.customer(contacts=[person], location=where, name=unique("S"), confirm_similar=True) for _ in "ab"
    )
    a, _ = lab.submit(customer_id=old["id"])
    b, _ = lab.submit(customer_id=fresh["id"])
    for s in (a, b):
        lab.ok(put_photo(lab.marketer, s["id"], jpeg()))
    engine_sql = (
        "UPDATE customers SET last_activity_at = now() - interval '3 years', "
        "location_agreed_at = now() - interval '91 days' WHERE id = :c",
        "UPDATE contacts SET updated_at = now() - interval '3 years' WHERE customer_id = :c",
        "UPDATE surveys SET status = 'rejected', rejection_reason = 'x', "
        "reviewed_at = now() - interval '31 days' WHERE customer_id = :c",
    )
    with uow("app", tenant_id=lab.world.tenant_id) as db:
        for sql in engine_sql:
            db.execute(text(sql), {"c": old["id"]})
    retention.apply(throw=True)
    then, now = (lab.owner.get(f"/customers/{c['id']}").json() for c in (old, fresh))
    assert then["contacts"] == [] and then["location_is_approximate"]
    assert (then["latitude"], then["longitude"]) == ("-1.29000", "36.82000")
    assert len(now["contacts"]) == 1 and now["latitude"] == "-1.28640"
    assert lab.owner.get(f"/surveys/{a['id']}").json()["photos"] == []
    assert len(lab.owner.get(f"/surveys/{b['id']}").json()["photos"]) == 1
    used, stored = photo_bytes(lab)
    assert used == stored
    event = lab.owner.get("/audit-events", params={"action": "retention.applied"}).json()["items"][0]
    assert event["actor_type"] == "system" and event["changes"] == {
        "contacts": 1,
        "locations": 1,
        "photos": 1,
        "ai_questions": 0,
        "supplier_contacts": 0,
        "delivery_people": 0,
        "requests": 0,
    }


def test_retention_settings(lab):
    r = lab.ok(lab.owner.get("/privacy/retention"))
    assert (r["version"], r["contact_months"]) == (0, 24)
    changed = lab.ok(lab.owner.put("/privacy/retention", {**r, "contact_months": 6}))
    assert (changed["version"], changed["contact_months"]) == (1, 6)
    assert lab.owner.put("/privacy/retention", {**r, "contact_months": 7}).json()["code"] == "stale_version"
    assert lab.owner.put("/privacy/retention", {**changed, "contact_months": 120}).status_code == 422
    assert lab.supervisor.get("/privacy/retention").status_code == 403


def test_erase_people_on_request(lab):
    person = {"name": "Mama Njeri", "phone": "0712345678", "notice_given": True}
    c = lab.customer(contacts=[person], location={"latitude": "1", "longitude": "1", "agreed": True})
    url = f"/privacy/customers/{c['id']}/erase-people"
    assert lab.supervisor.post(url, {"reason": "She asked"}).status_code == 403
    assert lab.ok(lab.owner.post(url, {"reason": "She asked"})) == {"contacts": 1}
    after = lab.owner.get(f"/customers/{c['id']}").json()
    assert after["contacts"] == [] and after["latitude"] is None


# --- Tenant isolation of everything new ---


def test_new_endpoints_do_not_cross_tenants(lab):
    other = Lab()
    shop = other.customer()
    survey, _ = other.submit(customer_id=shop["id"])
    photo = other.ok(put_photo(other.marketer, survey["id"], jpeg()))
    member = str(other.world.membership_id(other.marketer_email))
    api, x = lab.owner, str(uuid4())
    reads = [
        f"/customers/{shop['id']}", f"/surveys/{survey['id']}", f"/photos/{photo['id']}",
        f"/products/{other.product['id']}",
    ]  # fmt: skip
    assert [api.get(p).status_code for p in reads] == [404] * len(reads)
    writes = [
        api.patch(f"/customers/{shop['id']}", {"name": "Hacked", "version": 1}),
        api.put(f"/customers/{shop['id']}/contacts", {"contacts": []}),
        api.post(f"/surveys/{survey['id']}/approve", {"revision": 1}),
        api.post(f"/surveys/{survey['id']}/reject", {"revision": 1, "reason": "Nothing"}),
        put_photo(api, survey["id"], jpeg()),
        api.request("DELETE", f"/surveys/{survey['id']}/photos/{photo['id']}"),
        api.patch(f"/products/{other.product['id']}", {"name": "Hacked", "version": 1}),
        api.patch(f"/categories/{other.category['id']}", {"name": "Hacked", "version": 1}),
        api.post("/products", {"category_id": other.category["id"], "name": "Hacked"}),
        api.post("/assignments", {"membership_id": member, "town": "Nairobi"}),
        api.post("/follow-ups", {"customer_id": shop["id"], "due_on": "2030-01-01"}),
        api.post(f"/privacy/customers/{shop['id']}/erase-people", {"reason": "Nothing"}),
        api.post(f"/assignments/{x}/end"),
    ]
    assert [r.status_code for r in writes] == [404] * len(writes)
    item = lab.observation(variant_id=other.variant["id"], category_id=other.category["id"])
    r = lab.marketer.post("/surveys/submit", lab.survey(observations=[item]))
    assert r.json()["code"] == "unknown_product"
    for path in ("/customers", "/surveys", "/products", "/variants", "/categories", "/brands", "/assignments",
                 "/follow-ups?mine=false", "/prices", "/research/marketers", "/field-data"):  # fmt: skip
        body = api.get(path).text
        for secret in (shop["id"], survey["id"], other.variant["id"], other.category["id"], member):
            assert secret not in body, path


def test_platform_and_other_planes_cannot_read_research(lab):
    from sqlalchemy.exc import ProgrammingError

    lab.submit()
    for plane in ("platform", "auth", "worker"):
        for table in ("customers", "contacts", "surveys", "observations", "attachment_blobs"):
            with pytest.raises(ProgrammingError, match="permission denied"), uow(plane) as db:
                db.execute(text(f"SELECT * FROM {table}"))
    admin = Api().login(platform_admin()[0])
    assert admin.get("/customers").status_code == 403


def test_native_app_origin_gets_cors_without_credentials():
    api = Api()
    headers = {"Origin": "https://localhost", "Access-Control-Request-Method": "POST"}
    ok = api.http.options("/api/v1/surveys/submit", headers=headers)
    assert ok.headers["access-control-allow-origin"] == "https://localhost"
    assert "access-control-allow-credentials" not in ok.headers
    evil = api.http.options("/api/v1/surveys/submit", headers={**headers, "Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in evil.headers
