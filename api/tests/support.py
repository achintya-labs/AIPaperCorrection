"""Shared test fixtures. Sign-in is Tinyauth + LDAP; the tests replace both:

- the identity (who Tinyauth says is signed in) comes from an `X-Test-Email` header that `login()` sets on the client;
- the directory (who is enrolled, as what) is a FakeDirectory holding admin@x.io (admin) and ta@x.io (ta).
"""

import os

os.environ["DATABASE_URL"] = "sqlite://"

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import db as app_db
from app.auth.directory import (
    DirectoryError,
    DirUser,
    PasswordRejected,
    WrongPassword,
    get_directory,
)
from app.auth.identity import Identity, get_identity
from app.main import app
from app.models import Role, User

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestSession = sessionmaker(bind=engine, expire_on_commit=False)


def override_get_db():
    with TestSession() as s:
        yield s


class FakeDirectory:
    def __init__(self):
        self.users: dict[str, DirUser] = {}
        self.down = False
        self.passwords: dict[str, str] = {}  # uid -> password, for the people tests give one
        self.min_length = 8

    def add(self, email, role, name="", uid=None):
        self.users[email.lower()] = DirUser(uid or email.split("@")[0], email.lower(), name, role)

    def find(self, email):
        if self.down:
            raise DirectoryError("down")
        known = self.users.get(email.lower())
        if known is not None:
            return known
        # Tests create extra people straight in the users table; treat active ones as enrolled with their stored role.
        with TestSession() as s:
            u = s.query(User).filter(User.email == email, User.active).first()
        return DirUser(email.split("@")[0], u.email.lower(), u.name, u.role) if u else None

    def find_uid(self, uid):
        if self.down:
            raise DirectoryError("down")
        for u in self.users.values():
            if u.uid.lower() == uid.strip().lower():
                return u
        return None

    def change_password(self, uid, current, new):
        if self.down:
            raise DirectoryError("down")
        if not current or self.passwords.get(uid) != current:
            raise WrongPassword()
        if len(new) < self.min_length:
            raise PasswordRejected(f"Password must be at least {self.min_length} characters")
        self.passwords[uid] = new

    def members(self):
        if self.down:
            raise DirectoryError("down")
        out = dict(self.users)
        with TestSession() as s:
            for u in s.query(User).filter(User.active):  # people the test made straight in the table
                out.setdefault(u.email.lower(), DirUser(u.email.split("@")[0], u.email.lower(), u.name, u.role))
        return [u for u in out.values() if u.role is not None]


def fake_identity(request: Request) -> Identity:
    email = (request.headers.get("x-test-email") or "").strip()
    if not email:
        raise HTTPException(401, "Not authenticated")
    return Identity(
        email=email,
        name=request.headers.get("x-test-name", ""),
        username=request.headers.get("x-test-username", ""),
        provider=request.headers.get("x-test-provider", ""),
    )


@pytest.fixture()
def directory():
    d = FakeDirectory()
    d.add("admin@x.io", Role.admin, "Admin One")
    d.add("ta@x.io", Role.ta, "Tia")
    return d


@pytest.fixture()
def client(directory):
    app_db.Base.metadata.create_all(engine)
    with TestSession() as s:
        s.add(User(email="admin@x.io", role=Role.admin))
        s.add(User(email="ta@x.io", role=Role.ta))
        s.commit()
    app.dependency_overrides[app_db.get_db] = override_get_db
    app.dependency_overrides[get_identity] = fake_identity
    app.dependency_overrides[get_directory] = lambda: directory
    yield TestClient(app)
    app.dependency_overrides.clear()
    app_db.Base.metadata.drop_all(engine)


def login(client, email, password=None):
    """Act as this person from now on (the Tinyauth answer is faked). Returns /auth/me's response, so callers can assert
    on it: 200 enrolled, 403 not enrolled."""
    client.headers["X-Test-Email"] = email
    return client.get("/auth/me")
