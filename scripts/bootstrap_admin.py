"""Create the first company and company-admin employee account.

Required environment: DATABASE_URL, COMPANY_NAME, COMPANY_SLUG,
ADMIN_NAME, ADMIN_EMAIL, ADMIN_PASSWORD. Password must be 12+ chars.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from app.core.database import get_session_factory
from app.modules.company.models.company import Company
from app.modules.employee.models.employee import Employee


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=64)
    return salt.hex() + "$" + digest.hex()


async def main():
    name = os.environ["COMPANY_NAME"].strip()
    slug = os.environ["COMPANY_SLUG"].strip().lower()
    admin_name = os.environ["ADMIN_NAME"].strip()
    email = os.environ["ADMIN_EMAIL"].strip().lower()
    password = os.environ["ADMIN_PASSWORD"]

    if len(password) < 12 or len(password) > 128:
        raise SystemExit("ADMIN_PASSWORD must be between 12 and 128 characters.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,48}[a-z0-9]", slug):
        raise SystemExit("COMPANY_SLUG must be 3-50 lowercase letters, numbers or hyphens.")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise SystemExit("ADMIN_EMAIL is invalid.")

    factory = get_session_factory()
    async with factory() as session:
        company = (await session.execute(select(Company).where(Company.slug == slug))).scalar_one_or_none()
        if company is None:
            company = Company(name=name, slug=slug)
            session.add(company)
            await session.flush()

        existing = (await session.execute(select(Employee).where(Employee.email == email))).scalar_one_or_none()
        if existing:
            raise SystemExit("An employee already uses ADMIN_EMAIL; no changes were made.")

        admin = Employee(
            company_id=company.id,
            name=admin_name,
            email=email,
            password_hash=hash_password(password),
            roles=["company_admin", "hr_manager"],
            role="company_admin",
            is_active=True,
        )
        session.add(admin)
        await session.commit()
        print(f"Created company {company.slug} and administrator {admin.email}.")


if __name__ == "__main__":
    asyncio.run(main())
