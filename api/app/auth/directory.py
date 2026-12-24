"""The user directory (LDAP) behind SSO sign-in.

The gateway authenticates people; this module answers "is this email enrolled in Paper Grader, and as what?" from LDAP
group membership: members of the admin group are admins, members of the TA group are TAs, everyone else is not enrolled.
It only ever reads (a read-only bind account).
"""

import threading
import time
from dataclasses import dataclass
from typing import Protocol

from app.config import Settings, get_settings
from app.models import Role


class DirectoryError(Exception):
    """The directory could not be reached or answered unexpectedly."""


class WrongPassword(Exception):
    """The current password given for a password change is not the person's password."""


class PasswordRejected(Exception):
    """The directory refused the new password (too short, not allowed to change it, ...). The message is meant for the person."""


@dataclass(frozen=True)
class DirUser:
    uid: str
    email: str
    name: str
    role: Role | None  # None: in the directory but in neither group, so not enrolled


class Directory(Protocol):
    def find(self, email: str) -> DirUser | None: ...
    def find_uid(self, uid: str) -> DirUser | None: ...
    def members(self) -> list[DirUser]: ...
    def change_password(self, uid: str, current: str, new: str) -> None: ...


def _first(value) -> str:
    """ldap3 attribute values are lists (or a scalar for single-valued ones); take the first as a string."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    return str(value or "")


class LdapDirectory:
    """LDAP via ldap3. Works with any directory that has person entries under `ou=people,<base>` with `uid`, `mail`,
    `cn`/`displayName` and groups under `ou=groups,<base>` listing members by DN in `member` or `uniqueMember` (LLDAP,
    OpenLDAP groupOfNames/groupOfUniqueNames, 389-ds). Groups and lookups are cached for a few seconds."""

    def __init__(self, s: Settings, connect=None, connect_user=None):
        self.url, self.bind_dn, self.password = s.ldap_url, s.ldap_bind_dn, s.ldap_bind_password
        self.people_dn = f"{s.ldap_people_ou},{s.ldap_base_dn}"
        self.groups_dn = f"{s.ldap_groups_ou},{s.ldap_base_dn}"
        self.admin_group, self.ta_group = s.ldap_admin_group, s.ldap_ta_group
        self.ttl = s.ldap_cache_seconds
        self._connect = connect or self._real_connect
        self._connect_user = connect_user or self._real_connect_user
        self._lock = threading.Lock()
        self._cache: dict = {}

    def _real_connect(self):
        import ldap3
        server = ldap3.Server(self.url, get_info=ldap3.NONE, connect_timeout=5)
        return ldap3.Connection(
            server, user=self.bind_dn or None, password=self.password or None, auto_bind=True,
            receive_timeout=10, raise_exceptions=True,
        )

    def _real_connect_user(self, dn: str, password: str):
        """A connection bound as the person themself (not the read-only account): raises if the password is wrong."""
        import ldap3
        server = ldap3.Server(self.url, get_info=ldap3.NONE, connect_timeout=5)
        return ldap3.Connection(server, user=dn, password=password, auto_bind=True, receive_timeout=10, raise_exceptions=True)

    def _cached(self, key, fn):
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < self.ttl:
                return hit[1]
        value = fn()
        with self._lock:
            self._cache[key] = (now, value)
        return value

    def _search(self, base: str, flt: str, attrs: list[str]) -> list:
        try:
            conn = self._connect()
            try:
                conn.search(base, flt, attributes=attrs)
                return list(conn.entries)
            finally:
                conn.unbind()
        except Exception as e:  # ldap3 raises many LDAP*Exception types
            raise DirectoryError(f"LDAP error: {e}") from e

    def _group_members(self) -> dict[str, set[str]]:
        def load():
            from ldap3.utils.conv import escape_filter_chars as esc
            out: dict[str, set[str]] = {self.admin_group: set(), self.ta_group: set()}
            flt = f"(|(cn={esc(self.admin_group)})(cn={esc(self.ta_group)}))"
            for e in self._search(self.groups_dn, flt, ["cn", "member", "uniqueMember"]):
                cn = _first(e["cn"].value)
                dns = set()
                for attr in ("member", "uniqueMember"):
                    if attr in e.entry_attributes:
                        v = e[attr].value
                        dns |= {str(x).lower() for x in (v if isinstance(v, list) else [v] if v else [])}
                if cn in out:
                    out[cn] |= dns
            return out
        return self._cached("groups", load)

    def _role(self, dn: str) -> Role | None:
        groups = self._group_members()
        d = dn.lower()
        if d in groups[self.admin_group]:
            return Role.admin
        if d in groups[self.ta_group]:
            return Role.ta
        return None

    def _to_user(self, entry) -> DirUser | None:
        attrs = entry.entry_attributes
        mail = _first(entry["mail"].value) if "mail" in attrs else ""
        if not mail:
            return None
        name = _first(entry["displayName"].value) if "displayName" in attrs else ""
        if not name and "cn" in attrs:
            name = _first(entry["cn"].value)
        uid = _first(entry["uid"].value) if "uid" in attrs else ""
        return DirUser(uid=uid or mail.lower(), email=mail.lower(), name=name, role=self._role(entry.entry_dn))

    _ATTRS = ["uid", "mail", "cn", "displayName"]

    def find(self, email: str) -> DirUser | None:
        from ldap3.utils.conv import escape_filter_chars as esc

        def load():
            entries = self._search(self.people_dn, f"(&(objectClass=person)(mail={esc(email)}))", self._ATTRS)
            users = [u for u in (self._to_user(e) for e in entries) if u]
            return users[0] if len(users) == 1 else None  # two entries with one mail: refuse to guess
        return self._cached(("find", email.lower()), load)

    def find_uid(self, uid: str) -> DirUser | None:
        """The person with this LDAP uid (their login name; it cannot be edited, unlike mail), or None."""
        from ldap3.utils.conv import escape_filter_chars as esc

        def load():
            if not uid.strip():
                return None
            entries = self._search(self.people_dn, f"(&(objectClass=person)(uid={esc(uid.strip())}))", self._ATTRS)
            users = [u for u in (self._to_user(e) for e in entries) if u]
            return users[0] if len(users) == 1 else None
        return self._cached(("uid", uid.strip().lower()), load)

    def change_password(self, uid: str, current: str, new: str) -> None:
        """Change this person's own password: bind as them with the current one (so it is proved), then send the standard password-modify
        request (RFC 3062) on that connection. The read-only account is never involved. Raises WrongPassword, PasswordRejected or DirectoryError."""
        from ldap3.core.exceptions import (
            LDAPBindError,
            LDAPConstraintViolationResult,
            LDAPException,
            LDAPInsufficientAccessRightsResult,
            LDAPInvalidCredentialsResult,
            LDAPUnwillingToPerformResult,
        )
        from ldap3.utils.dn import escape_rdn

        if not current or not uid.strip():  # an empty password would be an anonymous bind, which "succeeds"
            raise WrongPassword()
        dn = f"uid={escape_rdn(uid.strip())},{self.people_dn}"
        try:
            conn = self._connect_user(dn, current)
        except (LDAPBindError, LDAPInvalidCredentialsResult) as e:
            raise WrongPassword() from e
        except Exception as e:
            raise DirectoryError(f"LDAP error: {e}") from e
        try:
            ok = conn.extend.standard.modify_password(user=dn, old_password=current, new_password=new)
            if ok is False:
                raise PasswordRejected(_ldap_reason(conn) or "The directory did not accept the new password")
        except PasswordRejected:
            raise
        except LDAPInvalidCredentialsResult as e:
            raise WrongPassword() from e
        except (LDAPConstraintViolationResult, LDAPUnwillingToPerformResult) as e:
            raise PasswordRejected(_ldap_reason(conn, e) or "The directory did not accept the new password") from e
        except LDAPInsufficientAccessRightsResult as e:
            raise PasswordRejected("Your account is not allowed to change its password here") from e
        except LDAPException as e:
            raise DirectoryError(f"LDAP error: {e}") from e
        finally:
            try:
                conn.unbind()
            except Exception:
                pass

    def members(self) -> list[DirUser]:
        def load():
            entries = self._search(self.people_dn, "(objectClass=person)", self._ATTRS)
            users = [u for u in (self._to_user(e) for e in entries) if u]
            seen: dict[str, int] = {}
            for u in users:
                seen[u.email] = seen.get(u.email, 0) + 1
            # Two entries on one email can't be told apart (find() refuses them too), so neither is listed.
            return sorted(
                (u for u in users if u.role is not None and seen[u.email] == 1), key=lambda u: (u.name or u.email).lower()
            )
        return self._cached("members", load)


def _ldap_reason(conn, exc: Exception | None = None) -> str:
    """The directory's own words for a refusal, when it gave any (for example LLDAP: 'Password must be at least 8 characters')."""
    result = getattr(conn, "result", None) or {}
    msg = (result.get("message") if isinstance(result, dict) else "") or getattr(exc, "message", "") or ""
    return str(msg).strip()[:300]


_instance: Directory | None = None


def get_directory() -> Directory:
    """FastAPI dependency (tests override it with a fake)."""
    global _instance
    if _instance is None:
        _instance = LdapDirectory(get_settings())
    return _instance
