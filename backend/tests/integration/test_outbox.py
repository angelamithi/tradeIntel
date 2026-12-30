import pytest
from sqlalchemy import text

from app.core.db import uow
from app.core.outbox import publish
from app.integrations import mail
from app.workers import outbox
from tests.integration.helpers import Api, link_token, mails, platform_admin, unique


def drain():
    while outbox.relay_once(50):
        pass


def events(tenant_id):
    with uow("worker") as db:
        return db.execute(
            text(
                "SELECT status, attempts, last_error FROM outbox_events WHERE tenant_id = :t ORDER BY created_at"
            ),
            {"t": tenant_id},
        ).all()


def make_due():
    with uow("worker") as db:
        db.execute(
            text("UPDATE outbox_events SET available_at = now() WHERE status IN ('pending', 'processing')")
        )


@pytest.fixture
def world(a):
    drain()
    return a


def invite(world):
    address = f"{unique('n')}@outbox.example"
    world.owner().post(
        "/invitations", {"email": address, "roles": [{"role_id": str(world.roles["auditor"])}]}
    )
    return address


def test_event_rolls_back_with_the_transaction(world):
    before = len(events(world.tenant_id))
    with pytest.raises(RuntimeError), uow("app", tenant_id=world.tenant_id) as db:
        publish(db, "invitation.send", world.tenant_id, invitation_id="x")
        raise RuntimeError
    assert len(events(world.tenant_id)) == before


def test_failure_is_retried_and_the_retry_works(world, monkeypatch):
    address = invite(world)

    class Broken:
        def send(self, message):
            raise ConnectionError("mail server at secret-host is down")

    with monkeypatch.context() as m:
        m.setattr(mail, "get_mailer", Broken)
        outbox.relay_once()
    status, attempts, error = events(world.tenant_id)[-1]
    assert (status, attempts, error) == ("pending", 1, "ConnectionError")
    assert outbox.relay_once() == 0, "a retry must wait"
    make_due()
    drain()
    assert events(world.tenant_id)[-1][0] == "done"
    assert (
        Api().post("/auth/invitations/inspect", {"token": link_token(mails(address)[0])}).status_code == 200
    )


def test_event_is_parked_after_the_last_attempt(world, monkeypatch):
    invite(world)
    monkeypatch.setitem(outbox.HANDLERS, "invitation.send", lambda *_: 1 / 0)
    for _ in range(outbox.MAX_ATTEMPTS + 2):
        make_due()
        outbox.relay_once()
    assert events(world.tenant_id)[-1] == ("dead", outbox.MAX_ATTEMPTS, "ZeroDivisionError")


def test_event_of_a_crashed_worker_is_picked_up_again(world):
    address = invite(world)
    outbox._claim(10)
    assert outbox.relay_once() == 0
    make_due()
    drain()
    assert len(mails(address)) == 1


def test_no_mail_for_a_tenant_suspended_meanwhile(world):
    address = invite(world)
    admin = Api().login(platform_admin()[0])
    admin.post(f"/platform/tenants/{world.tenant_id}/suspend", {"reason": "Unpaid invoice"})
    drain()
    assert mails(address) == []


def test_handler_cannot_cross_tenants(world, b):
    """An event that names another tenant's invitation finds nothing."""
    foreign = b.owner().post(
        "/invitations",
        {"email": f"{unique('n')}@outbox.example", "roles": [{"role_id": str(b.roles["auditor"])}]},
    )
    drain()
    sent = len(mails())
    with uow("app", tenant_id=world.tenant_id) as db:
        publish(db, "invitation.send", world.tenant_id, invitation_id=foreign.json()["id"])
    drain()
    assert len(mails()) == sent


def test_celery_tasks_run():
    from app.workers.celery_app import purge, relay

    relay.apply(throw=True)
    purge.apply(throw=True)


def test_smtp_adapter_against_a_real_smtp_server(monkeypatch):
    from aiosmtpd.controller import Controller
    from aiosmtpd.handlers import Mailbox

    from app.core.config import get_settings

    received = []

    class Handler(Mailbox):
        def __init__(self):
            pass

        def handle_message(self, message):
            received.append(message)

        async def handle_DATA(self, server, session, envelope):
            received.append((envelope.rcpt_tos, envelope.content.decode()))
            return "250 OK"

    controller = Controller(Handler(), hostname="127.0.0.1", port=0)
    controller.port = 18025
    controller.start()
    try:
        monkeypatch.setattr(get_settings(), "mail_backend", "smtp")
        monkeypatch.setattr(get_settings(), "smtp_host", "127.0.0.1")
        monkeypatch.setattr(get_settings(), "smtp_port", 18025)
        mail.get_mailer().send(mail.build("x@y.example", "Line\r\nBcc: evil@z.example", "Habari"))
    finally:
        controller.stop()
    recipients, content = received[0]
    assert recipients == ["x@y.example"]
    assert "Habari" in content and "\r\nBcc:" not in content
