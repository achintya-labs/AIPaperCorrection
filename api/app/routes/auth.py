import logging
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, computed_field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import current_user, identity, require_admin, require_permission, sso
from app.auth.directory import (
    Directory,
    DirectoryError,
    PasswordRejected,
    WrongPassword,
    get_directory,
)
from app.config import get_settings
from app.db import get_db
from app.models import Grade, Role, User, submission_tas
from app.permissions import Permission, permissions_for

router = APIRouter(prefix="/auth", tags=["auth"])
log = logging.getLogger(__name__)


class UserOut(BaseModel):
    id: int
    email: str
    name: str
    role: Role

    model_config = {"from_attributes": True}

    @computed_field  # type: ignore[prop-decorator]  # what the role may do (app/permissions.py); the web app shows or hides pages and tabs from this
    @property
    def permissions(self) -> list[str]:
        return sorted(p.value for p in permissions_for(self.role))


class UserAdminOut(UserOut):
    """What admins see when managing users: includes activity so deletion can be an informed choice."""

    active: bool
    assigned_papers: int
    reviewed_grades: int


def _admin_out(db: Session, users: list[User]) -> list[UserAdminOut]:
    ids = [u.id for u in users]
    assigned = dict(
        db.execute(
            select(submission_tas.c.user_id, func.count())
            .where(submission_tas.c.user_id.in_(ids))
            .group_by(submission_tas.c.user_id)
        ).tuples().all()
    )
    reviewed = dict(
        db.execute(
            select(Grade.reviewed_by, func.count()).where(Grade.reviewed_by.in_(ids)).group_by(Grade.reviewed_by)
        ).tuples().all()
    )
    return [
        UserAdminOut(
            id=u.id,
            email=u.email,
            name=u.name,
            role=u.role,
            active=u.active,
            assigned_papers=assigned.get(u.id, 0),
            reviewed_grades=reviewed.get(u.id, 0),
        )
        for u in users
    ]


@router.post("/logout", status_code=204)
def logout(request: Request):
    """Sign out for real: ends the Tinyauth session and clears its cookie in the browser (the cookie is Tinyauth's, which this passes on).
    Not behind current_user: it must also work for someone who is signed in but not enrolled."""
    response = Response(status_code=204)
    for c in identity.logout(request):
        response.raw_headers.append((b"set-cookie", c.encode("latin-1")))
    return response


class MeOut(UserOut):
    password_change: bool = False  # the Account page offers a password form only when this server allows it (PASSWORD_CHANGE_ENABLED)


@router.get("/me", response_model=MeOut)
def me(user: User = Depends(current_user)):
    out = MeOut.model_validate(user)
    out.password_change = get_settings().password_change_enabled
    return out


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=8, max_length=1024)


# Wrong current passwords per person: this endpoint checks a password, so guessing at it is slowed down. In memory, per API process.
_MAX_FAILURES = 5
_WINDOW_SECONDS = 15 * 60
_failures: dict[int, list[float]] = {}
_failures_lock = threading.Lock()


def _recent_failures(user_id: int, now: float) -> list[float]:
    kept = [t for t in _failures.get(user_id, []) if now - t < _WINDOW_SECONDS]
    if kept:
        _failures[user_id] = kept
    else:
        _failures.pop(user_id, None)
    return kept


@router.post("/password", status_code=204)
def change_password(
    body: PasswordChange,
    user: User = Depends(current_user),
    directory: Directory = Depends(get_directory),
):
    """Change your own LDAP password. The API binds to the directory as you with `current_password` and sends the password-modify request on
    that connection, so nobody can change a password without knowing the current one. Only when PASSWORD_CHANGE_ENABLED is on."""
    if not get_settings().password_change_enabled:
        raise HTTPException(403, "Password changes are turned off on this server. Ask an administrator.")
    if body.new_password == body.current_password:
        raise HTTPException(422, "The new password must differ from the current one")
    if not user.ldap_uid:
        raise HTTPException(409, "Your account has no directory login, so it has no password to change here")
    now = time.monotonic()
    with _failures_lock:
        failed = _recent_failures(user.id, now)
        if len(failed) >= _MAX_FAILURES:
            wait = int(_WINDOW_SECONDS - (now - failed[0])) + 1
            raise HTTPException(429, "Too many wrong passwords. Try again later.", headers={"Retry-After": str(wait)})
    try:
        directory.change_password(user.ldap_uid, body.current_password, body.new_password)
    except WrongPassword:
        with _failures_lock:
            _failures.setdefault(user.id, []).append(now)
        log.warning("password change refused for uid %s: wrong current password", user.ldap_uid)
        raise HTTPException(400, "Your current password is not correct") from None
    except PasswordRejected as e:
        raise HTTPException(422, str(e)) from e
    except DirectoryError:
        raise HTTPException(503, "The user directory is unavailable") from None
    with _failures_lock:
        _failures.pop(user.id, None)
    log.info("password changed for uid %s", user.ldap_uid)
    return Response(status_code=204)


@router.get("/users", response_model=list[UserAdminOut], dependencies=[Depends(require_admin)])
def list_users(db: Session = Depends(get_db), directory: Directory = Depends(get_directory)):
    """The LDAP directory (enrolled users). The cache is synced first so every listed person has an id (for TA
    assignment) and people who left the groups drop out."""
    sso.sync_directory(db, directory)
    return _admin_out(db, list(db.scalars(select(User).order_by(User.id)).all()))


@router.get("/people", response_model=list[UserOut], dependencies=[Depends(require_permission(Permission.tab_papers))])
def list_people(db: Session = Depends(get_db)):
    """Active people by name and email only (no activity or account state), so the Papers tab can name the TAs assigned
    to each paper for roles that may see that tab but not manage users."""
    return db.scalars(select(User).where(User.active).order_by(User.id)).all()
