from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.core.db import uow
from app.workers.outbox import relay_once
from tests.integration.helpers import Api, link_token, mails, make_world, unique

REASON = {"reason": "Concurrency test"}


def race(*calls):
    with ThreadPoolExecutor(len(calls)) as pool:
        return [f.result() for f in [pool.submit(c) for c in calls]]


def test_two_owners_removing_each_other_leaves_one(a):
    for _ in range(5):
        world = make_world()
        second = world.member("tenant_owner")
        one, two = world.owner(), world.api(second)
        id_one, id_two = world.membership_id(world.owner_email), world.membership_id(second)
        results = race(
            lambda one=one, id_two=id_two: one.post(f"/memberships/{id_two}/remove", REASON),
            lambda two=two, id_one=id_one: two.post(f"/memberships/{id_one}/remove", REASON),
        )
        assert sorted(r.status_code for r in results) == [200, 403]
        with uow("app", tenant_id=world.tenant_id) as db:
            assert db.execute(text("SELECT count(*) FROM memberships WHERE status = 'active'")).scalar() == 1


def test_rights_revoked_while_waiting_for_the_lock(a):
    """A demoted administrator's request that was already in flight must not go through."""
    admin = a.member("tenant_administrator")
    api, owner = a.api(admin), a.owner()
    target = a.membership_id(a.member("auditor"))
    api.get("/memberships")
    with uow("app", tenant_id=a.tenant_id, user_id=a.owner_id) as db:
        db.execute(text("UPDATE tenants SET authz_version = authz_version + 1"))
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(api.post, f"/memberships/{target}/remove", REASON)
            db.execute(text("SELECT pg_sleep(0.4)"))
            db.execute(
                text("DELETE FROM membership_roles WHERE membership_id = :m"), {"m": a.membership_id(admin)}
            )
            db.commit()
            assert pending.result().status_code == 403
    assert owner.get(f"/memberships/{target}").json()["status"] == "active"


def test_seat_limit_holds_when_people_accept_together():
    world = make_world(seats=3)
    owner = world.owner()
    addresses = [f"{unique('p')}@seats.example" for _ in range(2)]
    for address in addresses:
        r = owner.post(
            "/invitations", {"email": address, "roles": [{"role_id": str(world.roles["accountant"])}]}
        )
        assert r.status_code == 201
    relay_once(100)
    with uow("platform") as db:
        db.execute(
            text("UPDATE subscriptions SET seat_limit = 2 WHERE tenant_id = :t"), {"t": world.tenant_id}
        )
    bodies = [
        {"token": link_token(mails(x)[-1]), "full_name": "New Person", "password": "Mvua-nyingi-2026"}
        for x in addresses
    ]
    results = race(*[lambda b=b: Api().post("/auth/invitations/accept", b) for b in bodies])
    assert sorted(r.status_code for r in results) == [204, 409]
    assert owner.get("/tenants/current/subscription").json()["seats_used"] == 2


def test_one_invitation_accepted_twice_at_once(a):
    address = f"{unique('p')}@twice.example"
    body = {"email": address, "roles": [{"role_id": str(a.roles["accountant"])}]}
    a.owner().post("/invitations", body)
    relay_once(100)
    accept = {"token": link_token(mails(address)[-1]), "full_name": "New", "password": "Mvua-nyingi-2026"}
    results = race(*[lambda: Api().post("/auth/invitations/accept", accept)] * 4)
    assert sorted(r.status_code for r in results) == [204, 404, 404, 404]


def test_parallel_refresh_with_one_token_ends_the_session(a):
    api = a.owner()
    cookie = {"Cookie": f"ti_refresh={api.http.cookies['ti_refresh']}"}
    results = race(*[lambda: Api().post("/auth/refresh", headers=cookie)] * 2)
    assert sorted(r.status_code for r in results) == [200, 401]
    assert api.get("/auth/me").status_code == 401


def test_relays_do_not_send_twice(a):
    owner = a.owner()
    addresses = [f"{unique('p')}@relay.example" for _ in range(12)]
    for address in addresses:
        owner.post("/invitations", {"email": address, "roles": [{"role_id": str(a.roles["accountant"])}]})
    race(*[lambda: relay_once(5)] * 6)
    while relay_once(50):
        pass
    assert [len(mails(x)) for x in addresses] == [1] * 12


def test_burst_does_not_starve_threads_and_connections(a):
    """Regression. Far more parallel requests than pooled connections used to deadlock: requests that held a
    connection waited for a thread, while every thread waited for a connection."""
    import asyncio
    import time

    import httpx

    from app.main import app

    api = a.owner()
    headers = {"Cookie": f"ti_access={api.http.cookies['ti_access']}"}

    async def burst():
        transport = httpx.ASGITransport(app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            calls = [client.get("/api/v1/branches", headers=headers, timeout=60) for _ in range(300)]
            return await asyncio.gather(*calls)

    started = time.perf_counter()
    results = asyncio.run(burst())
    assert {r.status_code for r in results} == {200}
    assert time.perf_counter() - started < 5, "the pool timeout is 5 seconds; reaching it means a deadlock"
