"""Password hashing, JWT verification, and role checks for Sprint 1."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import jwt
from pwdlib import PasswordHash

from app.core.config import settings

if TYPE_CHECKING:
    from app.modules.users.models import Role, User

_password_hash = PasswordHash.recommended()


class SecurityUtils:
    @staticmethod
    def hash_password(password: str) -> str:
        return _password_hash.hash(password)

    @staticmethod
    def verify_password(password: str, hashed: str) -> bool:
        return _password_hash.verify(password, hashed)

    @staticmethod
    def create_jwt(user: "User") -> str:
        return create_access_token(user.user_id, user.role.value)

    @staticmethod
    def decode_jwt(token: str) -> dict[str, Any]:
        try:
            payload = jwt.decode(
                token,
                settings.secret_key,
                algorithms=[settings.jwt_algorithm],
                options={"require": ["sub", "jti", "iat", "exp"]},
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise jwt.InvalidTokenError("Invalid token claims") from exc

        subject = payload["sub"]
        if (
            not isinstance(subject, str)
            or not subject.isascii()
            or not subject.isdecimal()
            or len(subject) > 10
            or not 0 < int(subject) <= 2_147_483_647
        ):
            raise jwt.InvalidTokenError("Invalid user identifier")
        token_id = payload["jti"]
        if not isinstance(token_id, str) or not token_id.strip() or len(token_id) > 64:
            raise jwt.InvalidTokenError("Invalid token identifier")
        for claim in ("iat", "exp"):
            if not isinstance(payload[claim], int) or isinstance(payload[claim], bool):
                raise jwt.InvalidTokenError("Invalid token timestamp")
        if payload["exp"] <= payload["iat"]:
            raise jwt.InvalidTokenError("Invalid token lifetime")
        return payload

    @staticmethod
    def verify_jwt(token: str) -> bool:
        try:
            SecurityUtils.decode_jwt(token)
        except jwt.PyJWTError:
            return False
        return True

    @staticmethod
    def check_role(user: "User", role: "Role") -> bool:
        return user.role == role


def hash_password(password: str) -> str:
    return SecurityUtils.hash_password(password)


def verify_password(password: str, hashed: str) -> bool:
    return SecurityUtils.verify_password(password, hashed)


DUMMY_HASH = hash_password("dummy-password-for-timing")


def create_access_token(user_id: int, role: str) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    return SecurityUtils.decode_jwt(token)
