"""Tenancy decision helper — row-level vs schema-per-tenant.

This is the *policy* layer for §2 of 01_ARCHITECTURE.md. It doesn't do DB ops itself;
it tells ops / provisioning whether to create a dedicated schema or keep row-level.

Decision matrix:
- Starter/Professional → row-level (company_id) today; graduate to schema-per-tenant
  when tenant has >250 employees or requests isolation (flag in tenant_settings).
- Enterprise → schema-per-tenant by default; dedicated DB if isolation_mode=dedicated_db.
- Migration script (scripts/migrate_to_schema.py) handles the actual pg_dump → schema move.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TenancyDecision:
    strategy: str  # row_level | schema_per_tenant | dedicated_db
    reason: str
    schema_name: str | None = None


def decide_tenancy(
    *,
    plan_code: str,
    employee_count: int,
    requested_isolation: str | None = None,
    slug: str,
) -> TenancyDecision:
    plan = plan_code.lower()
    if requested_isolation == "dedicated_db" or plan == "enterprise" and requested_isolation == "dedicated_db":
        return TenancyDecision(
            strategy="dedicated_db",
            reason="Enterprise opt-in to dedicated DB",
            schema_name=None,
        )
    if plan == "enterprise":
        return TenancyDecision(
            strategy="schema_per_tenant",
            reason="Enterprise defaults to schema-per-tenant",
            schema_name=f"tenant_{slug}",
        )
    if employee_count > 250 or requested_isolation == "schema":
        return TenancyDecision(
            strategy="schema_per_tenant",
            reason=f"Graduated: employee_count={employee_count} or requested schema isolation",
            schema_name=f"tenant_{slug}",
        )
    return TenancyDecision(strategy="row_level", reason="Default: row-level (company_id)", schema_name=None)


def provisioning_steps(decision: TenancyDecision) -> list[str]:
    if decision.strategy == "row_level":
        return [
            "INSERT INTO public.tenants (slug, schema_name, isolation_mode) VALUES (:slug, 'public', 'shared_schema')",
            "Seed default leave types via LeaveService.seed_default_leave_types",
        ]
    if decision.strategy == "schema_per_tenant":
        return [
            f"CREATE SCHEMA {decision.schema_name}",
            f"SET search_path TO {decision.schema_name}, public; -- then run alembic upgrade head --x-schema={decision.schema_name}",
            "INSERT INTO public.tenants (slug, schema_name, isolation_mode) VALUES (:slug, :schema, 'shared_schema')",
            "Seed tenant defaults (holidays for country, leave types, OT rules)",
        ]
    # dedicated_db
    return [
        "Provision RDS instance / DB per runbook",
        "Set public.tenants.dedicated_dsn + isolation_mode='dedicated_db'",
        "Run migrations against dedicated DSN",
        "Seed as above",
    ]
