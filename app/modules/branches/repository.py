from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.modules.branches.models import Branch


class BranchRepository:
    def __init__(self, db: Session):
        self.db = db

    def find_by_id(self, branch_id: int) -> Branch | None:
        return self.db.get(Branch, branch_id)

    def get_by_id(self, branch_id: int) -> Branch | None:
        return self.find_by_id(branch_id)

    def find_by_name(self, name: str) -> Branch | None:
        return self.db.scalar(
            select(Branch).where(
                func.lower(func.trim(Branch.name)) == name.strip().lower()
            )
        )

    def find_for_origin_region(self, origin_region: str) -> Branch | None:
        """Prefer an active service-region match, then an exact location match."""
        area = origin_region.strip().lower()
        if not area:
            return None
        region_matches = func.lower(func.trim(Branch.region)) == area
        location_matches = func.lower(func.trim(Branch.location)) == area
        return self.db.scalar(
            select(Branch)
            .where(Branch.is_active.is_(True), or_(region_matches, location_matches))
            # Multiple branches may serve an area; resolve ties consistently.
            .order_by(case((region_matches, 0), else_=1), Branch.branch_id)
            .limit(1)
        )

    def save(self, branch: Branch) -> Branch:
        self.db.add(branch)
        try:
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        self.db.refresh(branch)
        return branch

    def update(self, branch: Branch) -> Branch:
        return self.save(branch)
