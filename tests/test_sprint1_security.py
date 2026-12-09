from datetime import UTC, datetime, timedelta

import jwt
import pytest


@pytest.fixture
def claims(make_user):
    user = make_user()
    now = datetime.now(UTC)
    return {
        "sub": str(user.user_id),
        "jti": "test-token-identifier",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
        "role": "CUSTOMER",
    }


def signed_token(claims, algorithm=None, secret=None):
    from app.core.config import settings

    return jwt.encode(
        claims,
        secret or settings.secret_key,
        algorithm=algorithm or settings.jwt_algorithm,
    )


@pytest.mark.parametrize("missing", ["sub", "jti", "iat", "exp"])
def test_missing_claims_are_unauthorized(client, claims, missing):
    from app.core.security import SecurityUtils

    token = signed_token(
        {key: value for key, value in claims.items() if key != missing}
    )
    assert not SecurityUtils.verify_jwt(token)
    response = client.get("/api/users/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "changes",
    [
        {"sub": None},
        {"sub": "0"},
        {"sub": "-1"},
        {"sub": "invalid"},
        {"sub": "9" * 100},
        {"jti": None},
        {"jti": ""},
        {"jti": "x" * 65},
        {"iat": None},
        {"iat": 1.5},
        {"exp": None},
        {"exp": "invalid"},
    ],
)
def test_malformed_claims_are_unauthorized_instead_of_server_errors(
    client, claims, changes
):
    token = signed_token({**claims, **changes})
    assert (
        client.get(
            "/api/users/me", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 401
    )


@pytest.mark.parametrize(
    "invalid_kind", ["expired", "signature", "algorithm", "malformed"]
)
def test_invalid_tokens_are_rejected(client, claims, invalid_kind):
    from app.core.security import SecurityUtils

    if invalid_kind == "expired":
        token = signed_token(
            {**claims, "iat": claims["iat"] - 120, "exp": claims["iat"] - 60}
        )
    elif invalid_kind == "signature":
        token = signed_token(
            claims, secret="another-test-secret-with-at-least-32-bytes"
        )
    elif invalid_kind == "algorithm":
        token = signed_token(claims, algorithm="HS512")
    else:
        token = "not-a-jwt"
    assert not SecurityUtils.verify_jwt(token)
    assert (
        client.get(
            "/api/users/me", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 401
    )


def test_security_utils_and_logout_token_contract(db, make_user):
    from app.core.security import SecurityUtils
    from app.modules.users.models import Role
    from app.modules.users.repository import TokenRepository, UserRepository
    from app.modules.users.service import AuthService

    user = make_user()
    token = SecurityUtils.create_jwt(user)
    assert SecurityUtils.verify_jwt(token)
    assert SecurityUtils.check_role(user, Role.CUSTOMER)
    assert not SecurityUtils.check_role(user, Role.ADMIN)
    first = SecurityUtils.decode_jwt(token)
    second = SecurityUtils.decode_jwt(SecurityUtils.create_jwt(user))
    assert first["jti"] != second["jti"]
    service = AuthService(UserRepository(db), TokenRepository(db))
    assert service.get_profile(user.user_id) is user
    service.logout(token)
    assert TokenRepository(db).is_revoked(first["jti"])


def test_role_claim_does_not_override_current_database_role(client, claims):
    token = signed_token({**claims, "role": "SUPER_ADMIN"})
    assert (
        client.get(
            "/api/admin/staff", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 403
    )


def test_existing_token_observes_changed_staff_role(
    client, db, make_user, authorization
):
    from app.modules.users.models import Role, User

    user = make_user("ADMIN")
    headers = authorization(user)
    assert client.get("/api/admin/staff", headers=headers).status_code == 200
    # Simulate an administrative role change without issuing a new JWT.
    table = User.__table__
    db.expunge(user)
    db.execute(
        table.update().where(table.c.user_id == user.user_id).values(role=Role.CUSTOMER)
    )
    db.commit()
    assert client.get("/api/admin/staff", headers=headers).status_code == 403


def test_missing_credentials_are_unauthorized(client):
    response = client.get("/api/users/me")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
