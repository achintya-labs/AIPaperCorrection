"""Changing your own LDAP password on the Account page (POST /auth/password) and the directory operation behind it."""

import pytest
from ldap3.core.exceptions import (
    LDAPBindError,
    LDAPCommunicationError,
    LDAPConstraintViolationResult,
    LDAPInsufficientAccessRightsResult,
    LDAPInvalidCredentialsResult,
)

from app.auth.directory import (
    DirectoryError,
    LdapDirectory,
    PasswordRejected,
    WrongPassword,
)
from app.config import Settings, get_settings
from app.routes import auth as auth_routes
from tests.support import client, directory  # noqa: F401  (fixtures)

URL = "/auth/password"


@pytest.fixture(autouse=True)
def fresh_throttle(monkeypatch):
    auth_routes._failures.clear()
    monkeypatch.setattr(get_settings(), "password_change_enabled", True)
    yield
    auth_routes._failures.clear()


def as_ta(client, directory, password="old-secret-1"):
    directory.passwords["ta"] = password
    return {"X-Test-Email": "ta@x.io"}


def body(cur="old-secret-1", new="new-secret-2"):
    return {"current_password": cur, "new_password": new}


def test_me_says_whether_password_changes_are_allowed(client, directory, monkeypatch):
    h = as_ta(client, directory)
    assert client.get("/auth/me", headers=h).json()["password_change"] is True
    monkeypatch.setattr(get_settings(), "password_change_enabled", False)
    assert client.get("/auth/me", headers=h).json()["password_change"] is False


def test_password_is_changed_with_the_current_one(client, directory):
    h = as_ta(client, directory)
    r = client.post(URL, json=body(), headers=h)
    assert r.status_code == 204
    assert directory.passwords["ta"] == "new-secret-2"
    # and the old one no longer works
    assert client.post(URL, json=body(), headers=h).status_code == 400


def test_wrong_current_password_is_refused_and_changes_nothing(client, directory):
    h = as_ta(client, directory)
    r = client.post(URL, json=body(cur="nope-nope-1"), headers=h)
    assert r.status_code == 400 and "current password" in r.json()["detail"]
    assert directory.passwords["ta"] == "old-secret-1"


def test_wrong_guesses_are_throttled_then_a_right_one_still_waits(client, directory):
    h = as_ta(client, directory)
    for _ in range(5):
        assert client.post(URL, json=body(cur="guess-guess-1"), headers=h).status_code == 400
    r = client.post(URL, json=body(), headers=h)  # even the right password: locked for now
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert directory.passwords["ta"] == "old-secret-1"
    other = {"X-Test-Email": "admin@x.io"}  # somebody else is not affected
    directory.passwords["admin"] = "admin-secret-1"
    assert client.post(URL, json=body(cur="admin-secret-1"), headers=other).status_code == 204


def test_a_successful_change_clears_the_failures(client, directory):
    h = as_ta(client, directory)
    for _ in range(4):
        client.post(URL, json=body(cur="guess-guess-1"), headers=h)
    assert client.post(URL, json=body(), headers=h).status_code == 204
    for _ in range(4):  # the count started again
        assert client.post(URL, json=body(cur="guess-guess-1", new="another-one-3"), headers=h).status_code == 400


def test_the_new_password_must_be_new_and_acceptable(client, directory):
    h = as_ta(client, directory)
    assert client.post(URL, json=body(new="old-secret-1"), headers=h).status_code == 422  # same as current
    assert client.post(URL, json=body(new="short"), headers=h).status_code == 422  # below the minimum, refused up front
    directory.min_length = 20  # the directory's own rule (LLDAP's minimum), passed on in its words
    r = client.post(URL, json=body(), headers=h)
    assert r.status_code == 422 and "at least 20" in r.json()["detail"]
    assert client.post(URL, json={"current_password": "", "new_password": "new-secret-2"}, headers=h).status_code == 422
    assert directory.passwords["ta"] == "old-secret-1"


def test_it_can_be_turned_off(client, directory, monkeypatch):
    h = as_ta(client, directory)
    monkeypatch.setattr(get_settings(), "password_change_enabled", False)
    r = client.post(URL, json=body(), headers=h)
    assert r.status_code == 403 and "turned off" in r.json()["detail"]
    assert directory.passwords["ta"] == "old-secret-1"


def test_needs_a_signed_in_enrolled_person_and_a_reachable_directory(client, directory):
    assert client.post(URL, json=body()).status_code == 401
    assert client.post(URL, json=body(), headers={"X-Test-Email": "stranger@x.io"}).status_code == 403
    h = as_ta(client, directory)
    client.get("/auth/me", headers=h)  # signs in first, so only the password step meets the outage
    directory.down = True
    assert client.post(URL, json=body(), headers=h).status_code == 503


# --- the LDAP side, against a stand-in for ldap3's connection --------------------------------------------------------

class StubConn:
    def __init__(self, outcome=True, result=None):
        self.outcome, self.result = outcome, result or {}
        self.calls, self.unbound = [], False
        self.extend = type("E", (), {"standard": self})()

    def modify_password(self, user, old_password, new_password):
        self.calls.append((user, old_password, new_password))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def unbind(self):
        self.unbound = True


def ldap_dir(conn=None, bind_error=None):
    seen = []

    def connect_user(dn, password):
        seen.append((dn, password))
        if bind_error:
            raise bind_error
        return conn

    d = LdapDirectory(Settings(ldap_base_dn="dc=ex,dc=com"), connect_user=connect_user)
    d.seen = seen
    return d


def test_ldap_change_binds_as_the_person_and_sends_the_modify_request():
    conn = StubConn()
    d = ldap_dir(conn)
    d.change_password("ann", "old", "new-password")
    assert d.seen == [("uid=ann,ou=people,dc=ex,dc=com", "old")]
    assert conn.calls == [("uid=ann,ou=people,dc=ex,dc=com", "old", "new-password")] and conn.unbound


def test_ldap_uid_is_escaped_in_the_dn():
    conn = StubConn()
    d = ldap_dir(conn)
    d.change_password("a,ou=admin", "old", "new-password")
    assert d.seen[0][0] == "uid=a\\,ou\\=admin,ou=people,dc=ex,dc=com"  # the comma and the = cannot start another RDN


def test_ldap_wrong_current_password_is_wrong_password():
    for err in (LDAPBindError("bad"), LDAPInvalidCredentialsResult("bad")):
        with pytest.raises(WrongPassword):
            ldap_dir(bind_error=err).change_password("ann", "old", "new-password")
    conn = StubConn(outcome=LDAPInvalidCredentialsResult("bad"))  # refused at the modify step instead
    with pytest.raises(WrongPassword):
        ldap_dir(conn).change_password("ann", "old", "new-password")
    assert conn.unbound


def test_ldap_empty_password_never_reaches_the_directory():
    d = ldap_dir(StubConn())
    for cur in ("", None):
        with pytest.raises(WrongPassword):
            d.change_password("ann", cur, "new-password")
    with pytest.raises(WrongPassword):
        d.change_password("  ", "old", "new-password")
    assert d.seen == []  # an empty password would be an anonymous bind, which "succeeds"


def test_ldap_refusals_carry_the_directorys_words():
    conn = StubConn(outcome=LDAPConstraintViolationResult("x"), result={"message": "Password too short"})
    with pytest.raises(PasswordRejected, match="Password too short"):
        ldap_dir(conn).change_password("ann", "old", "new-password")
    conn = StubConn(outcome=False, result={"message": "nope"})
    with pytest.raises(PasswordRejected, match="nope"):
        ldap_dir(conn).change_password("ann", "old", "new-password")
    with pytest.raises(PasswordRejected, match="not allowed"):
        ldap_dir(StubConn(outcome=LDAPInsufficientAccessRightsResult("x"))).change_password("ann", "old", "new-password")


def test_ldap_outages_are_directory_errors():
    with pytest.raises(DirectoryError):
        ldap_dir(bind_error=OSError("refused")).change_password("ann", "old", "new-password")
    conn = StubConn(outcome=LDAPCommunicationError("gone"))
    with pytest.raises(DirectoryError):
        ldap_dir(conn).change_password("ann", "old", "new-password")
    assert conn.unbound
