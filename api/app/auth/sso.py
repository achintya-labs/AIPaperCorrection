"""SSO sign-in: the gateway has already authenticated the person; map them onto a (cached) users row.

LDAP is the source of truth for who may use the app and as what. The `users` table stays only because papers, grades and
assignments reference it by id: rows are matched by LDAP uid, else by case-insensitive email (so every pre-SSO user keeps
their id and their work), and created, renamed, re-roled or deactivated to follow the directory.
"""

import logging
import threading
import time
from collections.abc import Callable

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.directory import Directory, DirectoryError, DirUser
from app.models import Grade, User, submission_tas

log = logging.getLogger(__name__)


class EmailConflict(Exception):
    """The directory's email for this person is held by the cache row of a different person who still exists in the directory."""


UidExists = Callable[[str], bool]


def _gone(other: User, uid_exists: UidExists | None) -> bool:
    """True when `other` was linked to an LDAP person who has since left the directory: a stale row. Unknown (no `uid_exists`) counts as not gone."""
    uid = other.ldap_uid
    if not uid or uid_exists is None:
        return False
    return not uid_exists(uid)


def _adoptable(other: User, uid_exists: UidExists | None) -> bool:
    """A person's first sign-in may take over a row that nobody has linked yet (a user migrated from before LDAP: how they keep their papers) or
    one whose person has left the directory. Never a row linked to somebody who still exists."""
    return not other.ldap_uid or _gone(other, uid_exists)


def _find_cached(db: Session, entry: DirUser, uid_exists: UidExists | None = None) -> User | None:
    """The cache row for this directory person: their uid first. Only a row that is not linked to somebody else (no uid, or a uid that has left the
    directory) is adopted by email, so editing mail can never make one person take over another's row."""
    user = db.scalar(select(User).where(User.ldap_uid == entry.uid))
    if user is None:
        matches = db.scalars(select(User).where(func.lower(User.email) == entry.email.lower())).all()
        if len(matches) == 1:  # case-variant duplicates: refuse to guess
            if not _adoptable(matches[0], uid_exists):
                raise EmailConflict(entry.email)
            user = matches[0]
    return user


def _merge(db: Session, keep: User, drop: User) -> None:
    """Two cache rows for one email are one person (the email is the key): move everything of `drop` onto `keep`, then delete it.

    This happens when the directory's email for a person now equals an older row's email, e.g. a migrated legacy user whose old
    LDAP link no longer exists, or the built-in admin whose email was changed. Their papers, assignments and reviewed grades follow
    them instead of the sign-in failing on the unique email."""
    log.warning("merging users row %s (%s) into %s (same email %s)", drop.id, drop.ldap_uid, keep.id, keep.email)
    already = set(db.scalars(select(submission_tas.c.submission_id).where(submission_tas.c.user_id == keep.id)))
    mine = list(db.scalars(select(submission_tas.c.submission_id).where(submission_tas.c.user_id == drop.id)))
    db.execute(delete(submission_tas).where(submission_tas.c.user_id == drop.id))
    for sid in mine:
        if sid not in already:
            db.execute(submission_tas.insert().values(submission_id=sid, user_id=keep.id))
    db.execute(update(Grade).where(Grade.reviewed_by == drop.id).values(reviewed_by=keep.id))
    db.delete(drop)
    db.flush()


def _apply(user: User, entry: DirUser, name_hint: str = "", keep_email: bool = False) -> bool:
    """Copy the directory's view onto the cache row. True if anything changed. `keep_email`: leave the cached email alone."""
    want = {
        "ldap_uid": entry.uid,
        "email": entry.email,
        "name": entry.name or name_hint or user.name,
        "role": entry.role,
        "active": True,
    }
    if keep_email:
        del want["email"]
    changed = False
    for k, v in want.items():
        if getattr(user, k) != v:
            setattr(user, k, v)
            changed = True
    return changed


def sync_user(db: Session, entry: DirUser, name_hint: str = "", uid_exists: UidExists | None = None) -> User:
    """Create or update the cache row for an ENROLLED directory user and return it.

    The row is the person's uid. A person with no row yet adopts the row of their email only if it is unlinked or its uid has left the directory
    (`uid_exists`). Another row with the same email is merged into an existing person only when its uid has left the directory; otherwise they
    keep their old cached email and nobody is merged. Raises EmailConflict when a new person's email is held by a living account."""
    for attempt in (1, 2):
        user = _find_cached(db, entry, uid_exists)
        if user is None:
            user = User(email=entry.email, name=entry.name or name_hint, role=entry.role)
            user.ldap_uid = entry.uid
            db.add(user)
            try:
                db.commit()
            except IntegrityError:  # two first requests at once: the other one created it
                db.rollback()
                if attempt == 2:
                    raise
                continue
        else:
            clashes = db.scalars(select(User).where(func.lower(User.email) == entry.email.lower(), User.id != user.id)).all()
            stale = [o for o in clashes if _gone(o, uid_exists)]  # an unlinked row may be a real person who has not signed in yet: never absorbed
            for other in stale:
                _merge(db, keep=user, drop=other)
            held = len(stale) != len(clashes)
            if held:
                log.warning("directory email %s of uid %s is held by another living account; keeping the cached email %s",
                            entry.email, entry.uid, user.email)
            if _apply(user, entry, name_hint, keep_email=held) or stale:
                db.commit()
        return user
    raise RuntimeError("unreachable")


def sync_directory(db: Session, directory: Directory) -> None:
    """Make the cache match the whole directory: add/update every enrolled user, deactivate cached users who are no
    longer enrolled. Done when an admin lists users or imports papers, so TAs who never signed in can be assigned."""
    try:
        members = directory.members()
    except DirectoryError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The user directory is unavailable") from e
    seen: set[int] = set()
    uids = {e.uid for e in members}
    for entry in members:
        try:
            seen.add(sync_user(db, entry, uid_exists=lambda u: u in uids).id)
        except EmailConflict:
            log.warning("directory user %s (%s) not cached: the email belongs to another account", entry.uid, entry.email)
    stale = db.scalars(select(User).where(User.active, User.id.not_in(seen) if seen else User.active)).all()
    for u in stale:
        u.active = False
    if stale:
        db.commit()


def deactivate_cached(db: Session, email: str | None = None, uid: str | None = None) -> None:
    """A person the gateway let in is no longer enrolled: make sure their cache row stops counting (TA pools, imports). An LDAP login is
    found by its uid, never by the email (which could be somebody else's); anyone else by the email their sign-in provider vouched for."""
    if uid is not None:
        cond = func.lower(User.ldap_uid) == uid.strip().lower() if uid.strip() else None
    elif email is not None:
        cond = func.lower(User.email) == email.lower()
    else:
        cond = None
    if cond is None:
        return
    for u in db.scalars(select(User).where(cond, User.active)):
        u.active = False
    db.commit()


_SYNC_EVERY = 60.0  # seconds between background full syncs
_last_sync = float("-inf")  # time.monotonic() can be small (fresh VM), so 0 would not mean "long ago"
_sync_lock = threading.Lock()


def sync_directory_if_due(db: Session, directory: Directory, every: float = _SYNC_EVERY) -> None:
    """Keep every cached row (names, emails, roles, active) following the directory without anyone asking: called on
    requests, it does a full sync at most once per `every` seconds per process. A directory outage is not the caller's problem."""
    global _last_sync
    now = time.monotonic()
    if now - _last_sync < every or not _sync_lock.acquire(blocking=False):
        return
    try:
        if now - _last_sync < every:
            return
        _last_sync = now
        sync_directory(db, directory)
    except HTTPException:
        log.warning("periodic directory sync skipped: directory unavailable")
    except Exception:
        db.rollback()
        log.exception("periodic directory sync failed")
    finally:
        _sync_lock.release()
