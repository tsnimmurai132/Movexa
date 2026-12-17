from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.branches.repository import BranchRepository
from app.modules.branches.service import BranchService
from app.modules.shipments.repository import ShipmentRepository, StatusLogRepository
from app.modules.users.deps import require_roles
from app.modules.users.models import Role, User
from app.modules.users.repository import UserRepository

CurrentAdmin = Annotated[User, Depends(require_roles(Role.ADMIN, Role.SUPER_ADMIN))]
CurrentManager = Annotated[User, Depends(require_roles(Role.BRANCH_MANAGER))]


def get_branch_service(db: Annotated[Session, Depends(get_db)]) -> BranchService:
    return BranchService(
        BranchRepository(db),
        ShipmentRepository(db),
        StatusLogRepository(db),
        UserRepository(db),
    )
