from sqlalchemy.orm import Session

from app.modules.branches.models import Branch


class BranchRepository:
    def __init__(self, db: Session):
        self.db = db

    def find_by_id(self, branch_id: int) -> Branch | None:
        return self.db.get(Branch, branch_id)

    def get_by_id(self, branch_id: int) -> Branch | None:
        return self.find_by_id(branch_id)

    def save(self, branch: Branch) -> Branch:
        self.db.add(branch)
        self.db.commit()
        self.db.refresh(branch)
        return branch

    def update(self, branch: Branch) -> Branch:
        return self.save(branch)
