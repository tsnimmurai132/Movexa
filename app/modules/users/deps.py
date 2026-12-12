"""HTTP credential extraction and dependency wiring for user services."""

from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AuthError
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
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> dict:
    if credentials is None:
        raise AuthError("Not authenticated")
    return service.validate_access_token(credentials.credentials)


def get_current_user(
    payload: Annotated[dict, Depends(get_token_payload)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> User:
    return service.get_authenticated_user(payload)


def require_roles(*roles: Role):
    def checker(
        user: Annotated[User, Depends(get_current_user)],
        service: Annotated[AuthService, Depends(get_auth_service)],
    ) -> User:
        return service.authorize_roles(user, *roles)

    return checker
