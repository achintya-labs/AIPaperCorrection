"""app/auth/identity.py: the API believes only Tinyauth, using the visitor's own cookie (no identity headers)."""

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.auth import identity
from app.config import get_settings


def req(headers: dict[str, str]) -> Request:
    return Request({"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]})


@pytest.fixture(autouse=True)
def fresh_cache():
    identity._cache.clear()
    yield
    identity._cache.clear()


def fake_tinyauth(monkeypatch, answers):
    calls = []

    def get(url, headers, timeout):
        calls.append((url, headers["Cookie"]))
        status, body = answers(url, headers["Cookie"])
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(identity.httpx, "get", get)
    return calls


OK = {"auth": {"authenticated": True, "email": "ann@x.io", "name": "Ann"}}
NO = {"auth": {"authenticated": False, "email": "", "name": ""}}


def test_cookie_is_forwarded_and_identity_returned(monkeypatch):
    calls = fake_tinyauth(monkeypatch, lambda u, c: (200, OK if c == "tinyauth-session-1=good" else NO))
    who = identity.get_identity(req({"cookie": "tinyauth-session-1=good"}))
    assert (who.email, who.name) == ("ann@x.io", "Ann")
    assert calls == [("http://tinyauth:3000/api/context/user", "tinyauth-session-1=good")]


def test_username_and_provider_come_from_tinyauth(monkeypatch):
    body = {"auth": {"authenticated": True, "email": "ann@x.io", "name": "Ann", "username": " ann ", "providerId": "LDAP"}}
    fake_tinyauth(monkeypatch, lambda u, c: (200, body))
    who = identity.get_identity(req({"cookie": "c=1"}))
    assert (who.username, who.provider) == ("ann", "ldap")
    fake_tinyauth(monkeypatch, lambda u, c: (200, OK))  # an answer without them (older Tinyauth): both empty
    identity._cache.clear()
    who = identity.get_identity(req({"cookie": "c=2"}))
    assert (who.username, who.provider) == ("", "")


def test_forged_cookie_and_no_cookie_are_401_and_headers_are_ignored(monkeypatch):
    fake_tinyauth(monkeypatch, lambda u, c: (200, NO))
    with pytest.raises(HTTPException) as e:
        identity.get_identity(req({"cookie": "tinyauth-session-1=forged", "remote-email": "admin@x.io"}))
    assert e.value.status_code == 401
    with pytest.raises(HTTPException) as e:
        identity.get_identity(req({"remote-email": "admin@x.io"}))
    assert e.value.status_code == 401


def test_tinyauth_down_is_503(monkeypatch):
    def boom(url, headers, timeout):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(identity.httpx, "get", boom)
    with pytest.raises(HTTPException) as e:
        identity.get_identity(req({"cookie": "c=1"}))
    assert e.value.status_code == 503


def test_answer_is_cached_briefly(monkeypatch):
    calls = fake_tinyauth(monkeypatch, lambda u, c: (200, OK))
    for _ in range(3):
        identity.get_identity(req({"cookie": "c=1"}))
    assert len(calls) == 1


def test_instance_is_chosen_by_forwarded_host(monkeypatch):
    monkeypatch.setattr(get_settings(), "tinyauth_instances", "b.example.org:5904=http://tinyauth-b:3000")
    calls = fake_tinyauth(monkeypatch, lambda u, c: (200, OK))
    identity.get_identity(req({"cookie": "c=1", "x-forwarded-host": "b.example.org:5904"}))
    identity.get_identity(req({"cookie": "c=1", "x-forwarded-host": "a.example.org:5904"}))
    assert [c[0] for c in calls] == ["http://tinyauth-b:3000/api/context/user", "http://tinyauth:3000/api/context/user"]


def test_logout_ends_the_tinyauth_session_and_passes_its_cookie_clearing_on(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    seen = []

    def post(url, headers, timeout):
        seen.append((url, headers["Cookie"]))
        return httpx.Response(
            200, json={"status": 200}, headers=[("set-cookie", "tinyauth-session-1=; Path=/; Domain=x.io; Max-Age=0")], request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(identity.httpx, "post", post)
    identity._cache["k"] = (1e18, None)
    c = TestClient(app)
    r = c.post("/auth/logout", headers={"cookie": "tinyauth-session-1=abc"})
    assert r.status_code == 204 and "Max-Age=0" in r.headers["set-cookie"] and "Domain=x.io" in r.headers["set-cookie"]
    assert seen == [("http://tinyauth:3000/api/user/logout", "tinyauth-session-1=abc")]
    assert c.post("/auth/logout").status_code == 204 and len(seen) == 1  # no cookie: nothing to end

    def boom(url, headers, timeout):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(identity.httpx, "post", boom)
    assert c.post("/auth/logout", headers={"cookie": "a=b"}).status_code == 503
