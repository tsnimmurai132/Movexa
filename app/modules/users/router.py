"""HTTP endpoints and response contracts; user use cases live in services."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.modules.users.deps import (
    get_auth_service,
    get_current_user,
    get_staff_service,
    get_token_payload,
    require_roles,
)
from app.modules.users.models import Role, User
from app.modules.users.routes import router as registration_router
from app.modules.users.schemas import (
    AdminCreateIn,
    LoginIn,
    ProfileUpdateIn,
    StaffCreateIn,
    StaffUpdateIn,
    TokenOut,
    UserOut,
)
from app.modules.users.service import AuthService, UserManagementService

auth_router = APIRouter(prefix="/api/auth", tags=["auth"])
users_router = APIRouter(prefix="/api/users", tags=["profile"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin"])
super_admin_router = APIRouter(prefix="/api/super-admin", tags=["super-admin"])

auth_router.include_router(registration_router)


@auth_router.post("/login", response_model=TokenOut)
def login(
    data: LoginIn, service: Annotated[AuthService, Depends(get_auth_service)]
) -> TokenOut:
    return service.login(data)


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    payload: Annotated[dict, Depends(get_token_payload)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> None:
    service.logout(payload)


@users_router.get("/me", response_model=UserOut)
def read_me(
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> User:
    return service.get_profile(user.user_id)


@users_router.put("/me", response_model=UserOut)
def update_me(
    data: ProfileUpdateIn,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> User:
    return service.update_profile(user.user_id, data)


@admin_router.post(
    "/staff",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles(Role.ADMIN, Role.SUPER_ADMIN))],
)
def create_staff(
    data: StaffCreateIn,
    service: Annotated[UserManagementService, Depends(get_staff_service)],
) -> User:
    return service.create_staff_account(data)


@admin_router.get(
    "/staff",
    response_model=list[UserOut],
    dependencies=[Depends(require_roles(Role.ADMIN, Role.SUPER_ADMIN))],
)
def list_staff(
    service: Annotated[UserManagementService, Depends(get_staff_service)],
    role: Annotated[Role | None, Query()] = None,
) -> list[User]:
    return service.list_staff(role)


@admin_router.patch(
    "/staff/{user_id}",
    response_model=UserOut,
    dependencies=[Depends(require_roles(Role.ADMIN, Role.SUPER_ADMIN))],
)
def update_staff(
    user_id: int,
    data: StaffUpdateIn,
    service: Annotated[UserManagementService, Depends(get_staff_service)],
) -> User:
    return service.update_staff(user_id, data)


@super_admin_router.post(
    "/admins",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles(Role.SUPER_ADMIN))],
)
def create_admin(
    data: AdminCreateIn,
    service: Annotated[UserManagementService, Depends(get_staff_service)],
) -> User:
    return service.create_admin_account(data)
