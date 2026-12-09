from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AuthError, ForbiddenError
from app.core.security import SecurityUtils, decode_access_token
from app.modules.branches.repository import BranchRepository
from app.modules.users.models import Role, User
from app.modules.users.repository import TokenRepository, UserRepository
from app.modules.users.service import AuthService, UserManagementService

bearer = HTTPBearer(auto_error=False)


def get_auth_service(db: Annotated[Session, Depends(get_db)]) -> AuthService:
    return AuthService(UserRepository(db), TokenRepository(db))


def get_staff_service(db: Annotated[Session, Depends(get_db)]) -> UserManagementService:
    return UserManagementService(UserRepository(db), BranchRepository(db))


get_user_management_service = get_staff_service


def get_token_payload(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    if credentials is None:
        raise AuthError("Not authenticated")
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.PyJWTError:
        raise AuthError("Invalid or expired token")
    if TokenRepository(db).is_revoked(payload["jti"]):
        raise AuthError("Token was logged out")
    return payload


def get_current_user(
    payload: Annotated[dict, Depends(get_token_payload)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        raise AuthError("Invalid token")
    user = UserRepository(db).find_by_id(user_id)
    if user is None or user.status != "ACTIVE":
        raise AuthError("User account is unavailable")
    return user


def require_roles(*roles: Role):
    def checker(user: Annotated[User, Depends(get_current_user)]) -> User:
        if not any(SecurityUtils.check_role(user, role) for role in roles):
            raise ForbiddenError("You do not have permission to do this")
        return user

    return checker
