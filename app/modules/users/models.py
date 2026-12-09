import enum
from datetime import datetime
from typing import ClassVar

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.modules.branches.models import Branch


class Role(str, enum.Enum):
    SUPER_ADMIN = "SUPER_ADMIN"
    ADMIN = "ADMIN"
    BRANCH_MANAGER = "BRANCH_MANAGER"
    DRIVER = "DRIVER"
    CUSTOMER = "CUSTOMER"


STAFF_ROLES = (Role.BRANCH_MANAGER, Role.DRIVER)


class User(Base):
    """Abstract user; concrete account types share the users table."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "(role IN ('BRANCH_MANAGER', 'DRIVER') AND branch_id IS NOT NULL) OR "
            "(role NOT IN ('BRANCH_MANAGER', 'DRIVER') AND branch_id IS NULL)",
            name="ck_users_staff_branch",
        ),
    )

    user_id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(Enum(Role, name="user_role"))
    branch_id: Mapped[int | None] = mapped_column(
        ForeignKey("branches.branch_id"), nullable=True
    )
    region: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="ACTIVE", server_default="ACTIVE"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    branch: Mapped[Branch | None] = relationship(back_populates="staff")

    __mapper_args__: ClassVar[dict[str, object]] = {
        "polymorphic_on": role,
        "polymorphic_abstract": True,
    }


class SuperAdmin(User):
    access_level: Mapped[str | None] = mapped_column(String(100), nullable=True)

    __mapper_args__: ClassVar[dict[str, object]] = {
        "polymorphic_identity": Role.SUPER_ADMIN
    }


class Admin(User):
    department: Mapped[str | None] = mapped_column(String(100), nullable=True)

    __mapper_args__: ClassVar[dict[str, object]] = {"polymorphic_identity": Role.ADMIN}


class BranchManager(User):
    department: Mapped[str | None] = mapped_column(
        String(100), nullable=True, use_existing_column=True
    )

    __mapper_args__: ClassVar[dict[str, object]] = {
        "polymorphic_identity": Role.BRANCH_MANAGER
    }


class Driver(User):
    license_number: Mapped[str | None] = mapped_column(String(50), nullable=True)

    __mapper_args__: ClassVar[dict[str, object]] = {"polymorphic_identity": Role.DRIVER}


class Customer(User):
    address: Mapped[str | None] = mapped_column(String(255), nullable=True)

    __mapper_args__: ClassVar[dict[str, object]] = {
        "polymorphic_identity": Role.CUSTOMER
    }


class RevokedToken(Base):
    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
