import warnings

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, InvalidRequestError, SAWarning


def test_user_is_abstract(db):
    from app.modules.users.models import User

    with pytest.raises(InvalidRequestError):
        User()


@pytest.mark.parametrize(
    ("role", "class_name", "field", "value"),
    [
        ("SUPER_ADMIN", "SuperAdmin", "access_level", "system"),
        ("ADMIN", "Admin", "department", "Operations"),
        ("BRANCH_MANAGER", "BranchManager", "department", "Local Operations"),
        ("DRIVER", "Driver", "license_number", "UAE-12345"),
        ("CUSTOMER", "Customer", "address", "Dubai Marina"),
    ],
)
def test_concrete_users_round_trip(db, make_user, role, class_name, field, value):
    from app.modules.users.models import User

    user = make_user(role, **{field: value})
    user_id = user.user_id
    db.expunge_all()
    loaded = db.get(User, user_id)
    assert type(loaded).__name__ == class_name
    assert getattr(loaded, field) == value
    assert loaded.status == "ACTIVE"


def test_branch_employs_many_staff(db, branch, make_user):
    manager = make_user("BRANCH_MANAGER")
    driver = make_user("DRIVER")
    customer = make_user("CUSTOMER")
    db.refresh(branch)
    assert {user.user_id for user in branch.staff} == {manager.user_id, driver.user_id}
    assert manager.branch is branch and driver.branch is branch
    assert customer.branch is None


@pytest.mark.parametrize("role", ["DRIVER", "BRANCH_MANAGER"])
def test_staff_cannot_exist_without_branch(db, make_user, role):
    with pytest.raises(IntegrityError):
        make_user(role, branch_id=None)
    db.rollback()


def test_nonstaff_cannot_be_assigned_to_branch(db, branch, make_user):
    with pytest.raises(IntegrityError):
        make_user("CUSTOMER", branch_id=branch.branch_id)
    db.rollback()


def test_staff_branch_must_exist(db, make_user):
    with pytest.raises(IntegrityError):
        make_user("DRIVER", branch_id=99999)
    db.rollback()


def test_role_transition_reloads_subclass_and_clears_previous_fields(db, make_user):
    from app.modules.branches.repository import BranchRepository
    from app.modules.users.models import BranchManager, Driver, User
    from app.modules.users.repository import UserRepository
    from app.modules.users.schemas import StaffUpdateIn
    from app.modules.users.service import UserManagementService

    manager = make_user("BRANCH_MANAGER", department="Operations")
    user_id, branch_id = manager.user_id, manager.branch_id
    service = UserManagementService(UserRepository(db), BranchRepository(db))
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        driver = service.update_staff(
            user_id, StaffUpdateIn(role="DRIVER", license_number="UAE-42")
        )
        assert isinstance(driver, Driver)
        assert driver.branch_id == branch_id
        assert driver.license_number == "UAE-42"
        assert (
            db.scalar(
                select(User.__table__.c.department).where(User.user_id == user_id)
            )
            is None
        )
        service.manage_staff_roles(user_id, driver.role.BRANCH_MANAGER)
        restored = db.get(User, user_id)
        assert isinstance(restored, BranchManager)
        assert (
            db.scalar(
                select(User.__table__.c.license_number).where(User.user_id == user_id)
            )
            is None
        )


def test_repository_and_unique_email_contracts(db, make_user):
    from app.modules.branches.repository import BranchRepository
    from app.modules.users.repository import UserRepository
    from app.modules.users.service import UserManagementService

    user = make_user()
    repository = UserRepository(db)
    assert repository.find_by_id(user.user_id) is user
    assert repository.find_by_email(user.email) is user
    repository.update(user, {"full_name": "Updated User"})
    assert repository.find_by_id(user.user_id).full_name == "Updated User"
    service = UserManagementService(repository, BranchRepository(db))
    assert not service.validate_unique_email(f"  {user.email.upper()}  ")
    assert service.validate_unique_email("unused@example.com")
