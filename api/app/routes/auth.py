from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, computed_field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import identity
from app.auth import current_user, require_admin, require_permission, sso
from app.auth.directory import Directory, get_directory
from app.db import get_db
from app.models import Grade, Role, User, submission_tas
from app.permissions import Permission, permissions_for

router = APIRouter(prefix="/auth", tags=["auth"])


class UserOut(BaseModel):
    id: int
    email: str
    name: str
    role: Role

    model_config = {"from_attributes": True}

    @computed_field  # what the role may do (app/permissions.py); the web app shows or hides pages and tabs from this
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
        ).all()
    )
    reviewed = dict(
        db.execute(
            select(Grade.reviewed_by, func.count()).where(Grade.reviewed_by.in_(ids)).group_by(Grade.reviewed_by)
        ).all()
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


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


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
