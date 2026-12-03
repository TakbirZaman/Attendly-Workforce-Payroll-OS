"""Company repository used by tenant-scoped background jobs."""
from sqlalchemy import select
from app.modules.company.models.company import Company


class CompanyRepository:
    def __init__(self, session):
        self.session = session

    async def list_active_companies(self):
        # Company currently has no active/suspended state column. Until that
        # lifecycle is implemented, all provisioned companies are eligible.
        result = await self.session.execute(select(Company).order_by(Company.created_at))
        return list(result.scalars().all())
