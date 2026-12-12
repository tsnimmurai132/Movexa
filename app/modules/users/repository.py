"""User and token queries, writes, and database transaction handling."""

from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.modules.users.exceptions import ConcurrentUserUpdateError, DuplicateEmailError
from app.modules.users.models import STAFF_ROLES, RevokedToken, Role, User


def _is_email_conflict(error: IntegrityError) -> bool:
    # PostgreSQL identifies the index; SQLite identifies the constrained column.
    diagnostics = getattr(error.orig, "diag", None)
    return (
        getattr(diagnostics, "constraint_name", None) == "ix_users_email"
        or str(error.orig) == "UNIQUE constraint failed: users.email"
    )


class UserRepository:
    def __init__(self, db: Session):
        self.db = db

    def find_by_id(self, user_id: int) -> User | None:
        return self.db.get(User, user_id)

    def find_by_email(self, email: str) -> User | None:
        return self.db.scalar(select(User).where(User.email == email))

    def save(self, user: User) -> User:
        self.db.add(user)
        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            if _is_email_conflict(exc):
                raise DuplicateEmailError("Email already registered") from exc
            raise
        except StaleDataError as exc:
            self.db.rollback()
            raise ConcurrentUserUpdateError(
                "User account changed; retry the operation"
            ) from exc
        self.db.refresh(user)
        return user

    def update(self, user: User, changes: dict[str, Any] | None = None) -> User:
        changes = changes or {}
        if "role" in changes and changes["role"] != user.role:
            # A role transition changes the concrete ORM class. Update the row
            # atomically and reload it without the old instance in the identity map.
            user_id, old_role = user.user_id, user.role
            self.db.expunge(user)
            table = User.__table__
            try:
                result = self.db.execute(
                    table.update()
                    .where(table.c.user_id == user_id, table.c.role == old_role)
                    .values(**changes)
                )
                if result.rowcount != 1:
                    raise ConcurrentUserUpdateError(
                        "Staff account changed; retry the operation"
                    )
                self.db.commit()
            except StaleDataError as exc:
                self.db.rollback()
                raise ConcurrentUserUpdateError(
                    "Staff account changed; retry the operation"
                ) from exc
            except (SQLAlchemyError, ConcurrentUserUpdateError):
                self.db.rollback()
                raise
            self.db.expire_all()
            updated = self.find_by_id(user_id)
            if updated is None:
                raise ConcurrentUserUpdateError("Staff account no longer exists")
            return updated

        for field, value in changes.items():
            setattr(user, field, value)
        return self.save(user)

    def get_by_id(self, user_id: int) -> User | None:
        return self.find_by_id(user_id)

    def get_by_email(self, email: str) -> User | None:
        return self.find_by_email(email)

    def add(self, user: User) -> User:
        return self.save(user)

    def list_staff(self, role: Role | None = None) -> list[User]:
        stmt = select(User).where(User.role.in_(STAFF_ROLES))
        if role is not None:
            stmt = stmt.where(User.role == role)
        return list(self.db.scalars(stmt.order_by(User.user_id)))


class TokenRepository:
    def __init__(self, db: Session):
        self.db = db

    def revoke(self, jti: str, expires_at: datetime) -> None:
        self.db.merge(RevokedToken(jti=jti, expires_at=expires_at))
        self.db.commit()

    def is_revoked(self, jti: str) -> bool:
        return self.db.get(RevokedToken, jti) is not None

    def purge_expired(self, now: datetime) -> None:
        self.db.execute(delete(RevokedToken).where(RevokedToken.expires_at < now))
        self.db.commit()
