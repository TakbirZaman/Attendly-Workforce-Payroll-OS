"""Stub CompanyRepository for tasks.py"""
class CompanyRepository:
    def __init__(self, session):
        self.session = session
    async def list_active_companies(self):
        return []
