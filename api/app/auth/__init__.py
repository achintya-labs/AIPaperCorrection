from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import sso
from app.auth.directory import Directory, DirectoryError, get_directory
from app.auth.identity import Identity, get_identity
from app.db import get_db
from app.models import Role, User
from app.permissions import Permission, permissions_for


def current_user(
    who: Identity = Depends(get_identity),
    db: Session = Depends(get_db),
    directory: Directory = Depends(get_directory),
) -> User:
    """The signed-in person: Tinyauth says who they are (auth/identity.py), LDAP says whether they are enrolled and as what
    (admin or TA group). The users table is only a cache that grades and assignments point at."""
    try:
        entry = directory.find(who.email)
    except DirectoryError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The user directory is unavailable")
    if entry is None or entry.role is None:
        sso.deactivate_cached(db, who.email)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not enrolled in Paper Grader")
    user = sso.sync_user(db, entry, who.name[:255])
    sso.sync_directory_if_due(db, directory)
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != Role.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin only")
    return user


def require_permission(*needed: Permission):
    """Dependency factory: the signed-in user's role must grant every listed permission (see app/permissions.py).
    Returns the user, like current_user."""

    def check(user: User = Depends(current_user)) -> User:
        if not set(needed) <= permissions_for(user.role):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You don't have permission to do that")
        return user

    return check
