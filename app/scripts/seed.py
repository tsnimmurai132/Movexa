import sys

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.modules.branches.models import Branch
from app.modules.users.models import SuperAdmin, User


def seed_super_admin(db) -> None:
    if not settings.super_admin_email or not settings.super_admin_password:
        print(
            "SUPER_ADMIN_EMAIL / SUPER_ADMIN_PASSWORD not set: skipping the Super Admin."
        )
        return
    email = settings.super_admin_email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        print(f"Super Admin {email} already exists.")
        return
    db.add(
        SuperAdmin(
            full_name=settings.super_admin_name,
            email=email,
            phone="0000000000",
            password_hash=hash_password(settings.super_admin_password),
        )
    )
    db.commit()
    print(f"Created Super Admin {email}.")


def seed_branches(db) -> None:
    if db.scalar(select(Branch)):
        return
    db.add_all(
        [
            Branch(name="Main Branch", location="City Center"),
            Branch(name="North Branch", location="North District"),
        ]
    )
    db.commit()
    print("Created 2 sample branches.")


def main() -> None:
    with SessionLocal() as db:
        seed_super_admin(db)
        if "--dev" in sys.argv:
            seed_branches(db)


if __name__ == "__main__":
    main()
