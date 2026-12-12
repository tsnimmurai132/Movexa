"""Regression coverage for service rules and repository conflict boundaries."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.exc import IntegrityError


def test_duplicate_email_write_rolls_back_and_keeps_session_usable(db, make_user):
    from app.modules.users.exceptions import DuplicateEmailError
    from app.modules.users.models import Customer
    from app.modules.users.repository import UserRepository

    existing = make_user()
    email = existing.email
    repository = UserRepository(db)
    duplicate = Customer(
        full_name="Duplicate Customer",
        email=email,
        phone=existing.phone,
        password_hash=existing.password_hash,
    )
    with pytest.raises(DuplicateEmailError):
        repository.save(duplicate)
    assert repository.find_by_email(email) is existing
    assert make_user().user_id != existing.user_id


def test_unrelated_update_constraint_is_not_reported_as_duplicate_email(db, make_user):
    from app.modules.users.repository import UserRepository

    user = make_user("DRIVER")
    repository = UserRepository(db)
    with pytest.raises(IntegrityError):
        repository.update(user, {"branch_id": None})
    assert repository.find_by_id(user.user_id).branch_id is not None


@pytest.mark.parametrize("account_type", ["customer", "admin", "staff"])
def test_service_maps_duplicate_email_races_to_business_conflicts(
    db, registration_data, account_type
):
    from app.core.errors import ConflictError
    from app.modules.users.exceptions import DuplicateEmailError
    from app.modules.users.schemas import AdminCreateIn, RegisterIn, StaffCreateIn
    from app.modules.users.service import AuthService, UserManagementService

    users = Mock()
    users.find_by_email.return_value = None
    users.save.side_effect = DuplicateEmailError("Concurrent email registration")
    if account_type == "customer":
        service = AuthService(users, Mock())
        action = lambda: service.register(RegisterIn(**registration_data))
    else:
        branches = Mock()
        service = UserManagementService(users, branches)
        if account_type == "admin":
            action = lambda: service.create_admin_account(AdminCreateIn(**registration_data))
        else:
            action = lambda: service.create_staff_account(
                StaffCreateIn(**registration_data, role="DRIVER", branch_id=1)
            )
    with pytest.raises(ConflictError, match="Email already registered"):
        action()


def test_authentication_and_authorization_rules_work_without_http(db, make_user):
    from app.core.errors import AuthError, ForbiddenError
    from app.core.security import SecurityUtils
    from app.modules.users.models import Role
    from app.modules.users.repository import TokenRepository, UserRepository
    from app.modules.users.service import AuthService

    user = make_user()
    service = AuthService(UserRepository(db), TokenRepository(db))
    token = SecurityUtils.create_jwt(user)
    payload = service.validate_access_token(token)
    assert service.get_authenticated_user(payload) is user
    assert service.authorize_roles(user, Role.CUSTOMER) is user
    with pytest.raises(ForbiddenError):
        service.authorize_roles(user, Role.ADMIN, Role.SUPER_ADMIN)
    with pytest.raises(AuthError, match="Invalid or expired token"):
        service.validate_access_token("not-a-jwt")
    with pytest.raises(AuthError, match="Invalid token"):
        service.get_authenticated_user({})
    user.status = "INACTIVE"
    with pytest.raises(AuthError, match="User account is unavailable"):
        service.get_authenticated_user(payload)
    service.logout(payload)
    with pytest.raises(AuthError, match="Token was logged out"):
        service.validate_access_token(token)


def test_concurrent_role_change_is_a_business_conflict_and_can_be_retried(db, make_user):
    from app.core.errors import ConflictError
    from app.modules.branches.repository import BranchRepository
    from app.modules.users.models import Driver, Role, User
    from app.modules.users.repository import UserRepository
    from app.modules.users.schemas import StaffUpdateIn
    from app.modules.users.service import UserManagementService

    manager = make_user("BRANCH_MANAGER", department="Operations")
    user_id = manager.user_id
    # Simulate another writer changing the persisted role while the old ORM
    # instance remains cached in this request's session.
    table = User.__table__
    db.execute(
        table.update()
        .where(table.c.user_id == user_id)
        .values(role=Role.DRIVER, department=None)
    )
    db.commit()
    service = UserManagementService(UserRepository(db), BranchRepository(db))
    with pytest.raises(ConflictError, match="Staff account changed"):
        service.update_staff(user_id, StaffUpdateIn(role="DRIVER"))
    current = db.get(User, user_id)
    assert isinstance(current, Driver)
    updated = service.update_staff(user_id, StaffUpdateIn(license_number="UAE-RETRY"))
    assert updated.license_number == "UAE-RETRY"


def test_postgres_email_constraint_is_translated_without_a_diagnostic_query(db):
    from app.modules.users.exceptions import DuplicateEmailError
    from app.modules.users.models import Customer
    from app.modules.users.repository import UserRepository

    database_error = Exception("duplicate key value violates unique constraint")
    database_error.diag = SimpleNamespace(constraint_name="ix_users_email")
    session = Mock()
    session.commit.side_effect = IntegrityError("INSERT", {}, database_error)
    repository = UserRepository(session)
    with pytest.raises(DuplicateEmailError):
        repository.save(Customer(email="duplicate@example.com"))
    session.rollback.assert_called_once()
    session.scalar.assert_not_called()
