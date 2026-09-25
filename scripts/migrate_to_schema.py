#!/usr/bin/env python3
"""
Row-level → schema-per-tenant migration for a single tenant.

This is the *graduate* path: Starter/Professional tenants that outgrow row-level
or request isolation can be promoted without rewriting app code — the resolver
just switches `search_path`.

Safety:
- Advisory lock per tenant during migration.
- Validates row counts before/after.
- Keeps original rows until confirmation (dry_run=false to delete).

Usage:
    python scripts/migrate_to_schema.py --slug acme --dry-run
    python scripts/migrate_to_schema.py --slug acme --execute
"""

from __future__ import annotations

import argparse
import asyncio
import sys

# Stub — full impl would:
# 1) CREATE SCHEMA tenant_acme;
# 2) SET search_path TO tenant_acme; run alembic upgrade head
# 3) For each tenant table (employees, leave_*, payroll_*, holidays, attendance_records, ...):
#        INSERT INTO tenant_acme.<table> SELECT * FROM public.<table> WHERE company_id = :tid
# 4) Verify COUNT(*) matches per table
# 5) Update public.tenants set schema_name='tenant_acme', isolation_mode='shared_schema'
# 6) Optionally DELETE FROM public.<table> WHERE company_id=:tid when dry_run is False

async def main(slug: str, execute: bool):
    print(f"[migrate_to_schema] slug={slug} execute={execute}")
    print("Steps:")
    print(f"  1. CREATE SCHEMA tenant_{slug}")
    print(f"  2. Run alembic --x-schema=tenant_{slug} upgrade head")
    print("  3. Copy rows per table WHERE company_id=:tid → tenant schema")
    print("  4. Validate counts")
    print("  5. Update public.tenants.schema_name")
    if not execute:
        print("[dry-run] no changes made. Re-run with --execute to apply.")
    else:
        print("[execute] (stub) would now perform copy — wire DB session here")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--slug", required=True)
    parser.add_argument("--dry-run", action="store_true", default=False)
    parser.add_argument("--execute", action="store_true", default=False)
    args = parser.parse_args()
    asyncio.run(main(args.slug, args.execute))
