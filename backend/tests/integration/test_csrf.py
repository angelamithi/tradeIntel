import pytest

from tests.integration.helpers import PASSWORD, Api


@pytest.mark.parametrize(
    "headers,code",
    [
        ({"X-CSRF-Token": ""}, "csrf_failed"),
        ({"X-CSRF-Token": "guess"}, "csrf_failed"),
        ({"Origin": "https://evil.example"}, "origin_not_allowed"),
        ({"Origin": "null"}, "origin_not_allowed"),
        ({"Origin": ""}, "origin_not_allowed"),
    ],
)
def test_forged_requests_refused(a, headers, code):
    api = a.owner()
    r = api.post("/branches", {"code": "NBO", "name": "Nairobi"}, headers=headers)
    assert (r.status_code, r.json()["code"]) == (403, code)
    assert api.get("/branches").json()["items"] == []


def test_token_of_another_session_refused(a):
    first, second = a.owner(), a.owner()
    r = first.post("/branches", {"code": "NBO", "name": "Nairobi"}, headers={"X-CSRF-Token": second.csrf})
    assert r.json()["code"] == "csrf_failed"


@pytest.mark.parametrize("path", ["/auth/login", "/auth/refresh", "/auth/mfa/verify"])
def test_session_endpoints_require_known_origin(a, path):
    body = {"email": a.owner_email, "password": PASSWORD, "mfa_token": "x" * 30, "code": "123456"}
    r = a.owner().post(path, body, headers={"Origin": "https://evil.example"})
    assert r.json()["code"] == "origin_not_allowed"


def test_no_cors_headers_for_unknown_origin():
    r = Api().get("/auth/me", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers
