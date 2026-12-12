"""User business rules, authentication, authorization, and password hashing."""

from datetime import UTC, datetime
from typing import Any

import jwt

from app.core.config import settings
from app.core.errors import (
    AuthError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnprocessableError,
)
from app.core.security import (
    DUMMY_HASH,
    SecurityUtils,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.modules.branches.repository import BranchRepository
from app.modules.users.exceptions import ConcurrentUserUpdateError, DuplicateEmailError
from app.modules.users.models import (
    STAFF_ROLES,
    Admin,
    BranchManager,
    Customer,
    Driver,
    Role,
    User,
)
from app.modules.users.repository import TokenRepository, UserRepository
from app.modules.users.schemas import (
    AdminCreateIn,
    LoginIn,
    ProfileUpdateIn,
    RegisterIn,
    StaffCreateIn,
    StaffUpdateIn,
    TokenOut,
)


def normalize_email(email: str) -> str:
    return email.strip().lower()


class AuthService:
    def __init__(self, users: UserRepository, tokens: TokenRepository):
        self.users = users
        self.tokens = tokens

    def register(self, data: RegisterIn) -> Customer:
        email = normalize_email(data.email)
        if self.users.find_by_email(email):
            raise ConflictError("Email already registered")
        user = Customer(
            full_name=data.full_name,
            email=email,
            phone=data.phone,
            password_hash=hash_password(data.password),
            address=data.address,
            region=data.region,
        )
        try:
            return self.users.save(user)
        except DuplicateEmailError as exc:
            raise ConflictError("Email already registered") from exc

    def register_customer(self, data: RegisterIn) -> Customer:
        return self.register(data)

    def authenticate(self, email: str, password: str) -> TokenOut:
        user = self.users.find_by_email(normalize_email(email))
        valid = verify_password(password, user.password_hash if user else DUMMY_HASH)
        if user is None or not valid or user.status != "ACTIVE":
            raise AuthError("Incorrect email or password")
        token = SecurityUtils.create_jwt(user)
        return TokenOut(
            access_token=token,
            expires_in=settings.access_token_minutes * 60,
            role=user.role,
        )

    def login(self, data: LoginIn) -> TokenOut:
        return self.authenticate(str(data.email), data.password)

    def validate_access_token(self, token: str) -> dict[str, Any]:
        try:
            payload = decode_access_token(token)
        except jwt.PyJWTError as exc:
            raise AuthError("Invalid or expired token") from exc
        if self.tokens.is_revoked(payload["jti"]):
            raise AuthError("Token was logged out")
        return payload

    def get_authenticated_user(self, payload: dict[str, Any]) -> User:
        try:
            user_id = int(payload["sub"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AuthError("Invalid token") from exc
        user = self.users.find_by_id(user_id)
        if user is None or user.status != "ACTIVE":
            raise AuthError("User account is unavailable")
        return user

    def authorize_roles(self, user: User, *roles: Role) -> User:
        if not any(SecurityUtils.check_role(user, role) for role in roles):
            raise ForbiddenError("You do not have permission to do this")
        return user

    def logout(self, token: str | dict) -> None:
        payload = decode_access_token(token) if isinstance(token, str) else token
        now = datetime.now(UTC)
        self.tokens.purge_expired(now)
        self.tokens.revoke(
            payload["jti"], datetime.fromtimestamp(payload["exp"], tz=UTC)
        )

    def get_profile(self, user_id: int) -> User:
        user = self.users.find_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found")
        return user

    def update_profile(self, user_id: int, data: ProfileUpdateIn) -> User:
        user = self.get_profile(user_id)
        changes = data.model_dump(exclude_unset=True)
        allowed = {"full_name", "phone", "region"}
        if isinstance(user, Customer):
            allowed.add("address")
        if isinstance(user, (Admin, BranchManager)):
            allowed.add("department")
        if isinstance(user, Driver):
            allowed.add("license_number")
        if changes.keys() - allowed:
            raise UnprocessableError(
                "Profile field does not apply to this account type"
            )
        for field in ("full_name", "phone"):
            if changes.get(field) is None:
                changes.pop(field, None)
        return self.users.update(user, changes)


class UserManagementService:
    def __init__(self, users: UserRepository, branches: BranchRepository):
        self.users = users
        self.branches = branches

    def _check_branch(self, branch_id: int) -> None:
        if self.branches.get_by_id(branch_id) is None:
            raise NotFoundError("Branch not found")

    def validate_unique_email(self, email: str) -> bool:
        return self.users.find_by_email(normalize_email(email)) is None

    def _add(self, user: User) -> User:
        try:
            return self.users.save(user)
        except DuplicateEmailError as exc:
            raise ConflictError("Email already registered") from exc

    def create_staff_account(self, data: StaffCreateIn) -> User:
        role = Role(data.role.value)
        self._check_branch(data.branch_id)
        email = normalize_email(data.email)
        if not self.validate_unique_email(email):
            raise ConflictError("Email already registered")
        fields = {
            "full_name": data.full_name,
            "email": email,
            "phone": data.phone,
            "password_hash": hash_password(data.password),
            "branch_id": data.branch_id,
            "region": data.region,
        }
        if role == Role.DRIVER:
            if data.department is not None:
                raise UnprocessableError("Department only applies to a Branch Manager")
            user = Driver(**fields, license_number=data.license_number)
        else:
            if data.license_number is not None:
                raise UnprocessableError("License number only applies to a Driver")
            user = BranchManager(**fields, department=data.department)
        return self._add(user)

    def create_admin_account(self, data: AdminCreateIn) -> Admin:
        email = normalize_email(data.email)
        if not self.validate_unique_email(email):
            raise ConflictError("Email already registered")
        user = Admin(
            full_name=data.full_name,
            email=email,
            phone=data.phone,
            password_hash=hash_password(data.password),
            department=data.department,
            region=data.region,
        )
        return self._add(user)

    def create_staff(self, data: StaffCreateIn) -> User:
        return self.create_staff_account(data)

    def create_admin(self, data: AdminCreateIn) -> Admin:
        return self.create_admin_account(data)

    def manage_staff_roles(self, user_id: int, role: Role) -> None:
        if role not in STAFF_ROLES:
            raise UnprocessableError(
                "Only Branch Manager and Driver roles are staff roles"
            )
        self.update_staff(user_id, StaffUpdateIn(role=role.value))

    def list_staff(self, role: Role | None = None) -> list[User]:
        return self.users.list_staff(role)

    def update_staff(self, user_id: int, data: StaffUpdateIn) -> User:
        user = self.users.get_by_id(user_id)
        if user is None or user.role not in STAFF_ROLES:
            raise NotFoundError("Staff account not found")
        changes = data.model_dump(exclude_unset=True)
        if "branch_id" in changes and changes["branch_id"] is None:
            raise UnprocessableError("A staff account must have a branch")
        if "role" in changes and changes["role"] is None:
            raise UnprocessableError("A staff account must have a role")
        new_role = Role(changes["role"].value) if changes.get("role") else user.role
        new_branch = changes.get("branch_id", user.branch_id)
        self._check_branch(new_branch)
        if "department" in changes and new_role != Role.BRANCH_MANAGER:
            raise UnprocessableError("Department only applies to a Branch Manager")
        if "license_number" in changes and new_role != Role.DRIVER:
            raise UnprocessableError("License number only applies to a Driver")
        if "role" in changes:
            changes["role"] = new_role
        if new_role != user.role:
            changes["department"] = (
                changes.get("department") if new_role == Role.BRANCH_MANAGER else None
            )
            changes["license_number"] = (
                changes.get("license_number") if new_role == Role.DRIVER else None
            )
        try:
            return self.users.update(user, changes)
        except ConcurrentUserUpdateError as exc:
            raise ConflictError(str(exc)) from exc


# Keep the existing dependency import working while exposing the UML service name.
StaffService = UserManagementService
