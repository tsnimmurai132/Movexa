import pytest
from sqlalchemy import select


def test_customer_registration_hashes_password_and_does_not_assign_privileges(
    client, db, branch, registration_data
):
    from app.core.security import verify_password
    from app.modules.users.models import Customer, User

    response = client.post(
        "/api/auth/register",
        json={
            **registration_data,
            "role": "SUPER_ADMIN",
            "branch_id": branch.branch_id,
            "address": "Dubai Marina",
        },
    )
    assert response.status_code == 201
    profile = response.json()
    assert profile["role"] == "CUSTOMER" and profile["branch_id"] is None
    assert profile["status"] == "ACTIVE" and profile["address"] == "Dubai Marina"
    assert "password" not in profile and "password_hash" not in profile
    user = db.scalar(select(User).where(User.email == registration_data["email"]))
    assert isinstance(user, Customer)
    assert verify_password(registration_data["password"], user.password_hash)
    assert user.password_hash != registration_data["password"]
    duplicate = client.post(
        "/api/auth/register",
        json={**registration_data, "email": registration_data["email"].upper()},
    )
    assert duplicate.status_code == 409


@pytest.mark.parametrize(
    "changes",
    [
        {"email": "invalid"},
        {"password": "short"},
        {"full_name": " "},
        {"phone": "letters"},
    ],
)
def test_registration_validates_input(client, registration_data, changes):
    assert (
        client.post(
            "/api/auth/register", json={**registration_data, **changes}
        ).status_code
        == 422
    )


@pytest.mark.parametrize(
    "role", ["SUPER_ADMIN", "ADMIN", "BRANCH_MANAGER", "DRIVER", "CUSTOMER"]
)
def test_every_user_can_login_view_edit_and_logout(
    client, make_user, authorization, role
):
    user = make_user(role)
    headers = authorization(user)
    profile = client.get("/api/users/me", headers=headers)
    assert profile.status_code == 200 and profile.json()["user_id"] == user.user_id
    updated = client.put(
        "/api/users/me",
        headers=headers,
        json={"full_name": "Updated Name", "role": "SUPER_ADMIN"},
    )
    assert updated.status_code == 200 and updated.json()["full_name"] == "Updated Name"
    assert updated.json()["role"] == role
    assert client.post("/api/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/users/me", headers=headers).status_code == 401


@pytest.mark.parametrize("actor_role", ["ADMIN", "SUPER_ADMIN"])
@pytest.mark.parametrize("staff_role", ["BRANCH_MANAGER", "DRIVER"])
def test_administrators_create_staff(
    client, make_user, authorization, branch, registration_data, actor_role, staff_role
):
    headers = authorization(make_user(actor_role))
    specialized = (
        {"department": "Operations"}
        if staff_role == "BRANCH_MANAGER"
        else {"license_number": "UAE-1"}
    )
    response = client.post(
        "/api/admin/staff",
        headers=headers,
        json={
            **registration_data,
            "role": staff_role,
            "branch_id": branch.branch_id,
            **specialized,
        },
    )
    assert response.status_code == 201
    assert response.json()["role"] == staff_role
    assert response.json()["branch_id"] == branch.branch_id
    assert client.get("/api/admin/staff", headers=headers).status_code == 200
    assert (
        client.get(
            "/api/admin/staff", headers=headers, params={"role": staff_role}
        ).json()[0]["role"]
        == staff_role
    )


@pytest.mark.parametrize("actor_role", ["CUSTOMER", "DRIVER", "BRANCH_MANAGER"])
def test_other_users_cannot_manage_staff(
    client, make_user, authorization, branch, registration_data, actor_role
):
    headers = authorization(make_user(actor_role))
    target = make_user("DRIVER")
    assert (
        client.post(
            "/api/admin/staff",
            headers=headers,
            json={**registration_data, "role": "DRIVER", "branch_id": branch.branch_id},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/admin/staff/{target.user_id}",
            headers=headers,
            json={"role": "BRANCH_MANAGER"},
        ).status_code
        == 403
    )


@pytest.mark.parametrize("actor_role", ["ADMIN", "SUPER_ADMIN"])
def test_administrators_manage_only_staff_roles(
    client, make_user, authorization, actor_role
):
    headers = authorization(make_user(actor_role))
    target = make_user("BRANCH_MANAGER", department="Operations")
    response = client.patch(
        f"/api/admin/staff/{target.user_id}",
        headers=headers,
        json={"role": "DRIVER", "license_number": "UAE-2"},
    )
    assert response.status_code == 200
    assert response.json()["role"] == "DRIVER" and response.json()["department"] is None
    assert response.json()["license_number"] == "UAE-2"
    assert (
        client.patch(
            f"/api/admin/staff/{target.user_id}",
            headers=headers,
            json={"role": "SUPER_ADMIN"},
        ).status_code
        == 422
    )


@pytest.mark.parametrize(
    "actor_role", ["SUPER_ADMIN", "ADMIN", "BRANCH_MANAGER", "DRIVER", "CUSTOMER"]
)
def test_only_super_admin_creates_admin(
    client, make_user, authorization, registration_data, actor_role
):
    response = client.post(
        "/api/super-admin/admins",
        headers=authorization(make_user(actor_role)),
        json={**registration_data, "department": "Operations"},
    )
    assert response.status_code == (201 if actor_role == "SUPER_ADMIN" else 403)
    if response.status_code == 201:
        assert response.json()["role"] == "ADMIN"
        assert response.json()["department"] == "Operations"


def test_staff_validation_and_missing_accounts(
    client, make_user, authorization, branch, registration_data
):
    headers = authorization(make_user("ADMIN"))
    assert (
        client.post(
            "/api/admin/staff",
            headers=headers,
            json={**registration_data, "role": "DRIVER", "branch_id": 99999},
        ).status_code
        == 404
    )
    target = make_user("DRIVER")
    assert (
        client.patch(
            f"/api/admin/staff/{target.user_id}",
            headers=headers,
            json={"branch_id": None},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/admin/staff/{target.user_id}", headers=headers, json={"role": None}
        ).status_code
        == 422
    )
    customer = make_user()
    assert (
        client.patch(
            f"/api/admin/staff/{customer.user_id}",
            headers=headers,
            json={"role": "DRIVER"},
        ).status_code
        == 404
    )


def test_profile_update_cannot_write_other_accounts_or_incompatible_fields(
    client, make_user, authorization
):
    first, second = make_user(), make_user()
    headers = authorization(first)
    response = client.put(
        "/api/users/me",
        headers=headers,
        json={
            "user_id": second.user_id,
            "full_name": "Own Profile",
            "password_hash": "injected",
        },
    )
    assert response.status_code == 200 and response.json()["user_id"] == first.user_id
    assert second.full_name == "Test User"
    assert (
        client.put(
            "/api/users/me", headers=headers, json={"license_number": "not-a-driver"}
        ).status_code
        == 422
    )


def test_disabled_account_cannot_authenticate_or_use_existing_token(
    client, db, make_user, authorization
):
    user = make_user()
    headers = authorization(user)
    user.status = "INACTIVE"
    db.commit()
    assert client.get("/api/users/me", headers=headers).status_code == 401
    assert (
        client.post(
            "/api/auth/login",
            json={"email": user.email, "password": "Sprint1-test-password!"},
        ).status_code
        == 401
    )
