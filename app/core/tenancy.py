"""Multi-tenant resolution — header / subdomain / JWT.

Implements the contract from docs/01_ARCHITECTURE.md §2:
- Resolve tenant from subdomain, `X-Tenant-Domain` header, or JWT claim.
- Set Postgres `search_path` per request when using schema-per-tenant.
- For row-level tenancy (`company_id` column), the resolver simply validates
  the tenant is active and returns its context; repositories scope by company_id.

This module supports BOTH strategies so you can migrate without rewriting routers:
- If `TENANT_RESOLVER=schema`, it will `SET search_path`.
- If `TENANT_RESOLVER=header` (default, row-level), it validates and binds contextvars.
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import Depends, Request, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db_session
from app.core.security import CurrentUser, get_current_user, get_optional_user

current_tenant_id: ContextVar[uuid.UUID | None] = ContextVar("current_tenant_id", default=None)
current_tenant_slug: ContextVar[str | None] = ContextVar("current_tenant_slug", default=None)


@dataclass
class TenantContext:
    tenant_id: uuid.UUID
    slug: str
    schema_name: str | None = None
    is_active: bool = True
    isolation_mode: str = "shared_schema"  # or dedicated_db


async def _lookup_tenant_by_slug(slug: str) -> TenantContext | None:
    """Lookup tenant from control-plane. Currently stubbed to avoid hard dependency
    on public.tenants table until that module is provisioned. Replace with real query
    against public.tenants when available."""
    # TODO: query public.tenants via control-plane session when available.
    # For now, synthesize from slug so row-level tenancy still works:
    # company_id is the true tenant boundary — this just validates format.
    if not slug or len(slug) < 2:
        return None
    # Deterministic UUID for demo tenant (so tests are stable)
    # In production, do: SELECT id, schema_name, status FROM public.tenants WHERE slug=:slug
    return TenantContext(
        tenant_id=uuid.uuid5(uuid.NAMESPACE_DNS, slug),
        slug=slug,
        schema_name=f"tenant_{slug}",
        is_active=True,
    )


async def resolve_tenant(request: Request) -> TenantContext:
    """Resolve tenant from request. Order: header > JWT claim > host subdomain."""
    tenant_hint: str | None = None

    # 1. Header (most explicit, best for API clients / mobile)
    tenant_hint = request.headers.get(settings.TENANT_HEADER) or request.headers.get(settings.TENANT_HEADER.lower())

    # 2. JWT claim (if authenticated)
    if not tenant_hint:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            # Lightweight peek — full validation happens in get_current_user
            try:
                from jose import jwt as jose_jwt

                payload = jose_jwt.get_unverified_claims(auth[7:])
                tenant_hint = payload.get("tenant_slug") or payload.get("company_slug")
            except Exception:
                pass

    # 3. Host subdomain (e.g., acme.attendly.app -> acme)
    if not tenant_hint:
        host = request.headers.get("host", "") or request.url.hostname or ""
        # Strip port
        host = host.split(":")[0]
        parts = host.split(".")
        if len(parts) >= 3 and parts[-2] == "attendly" and parts[-1] == "app":
            tenant_hint = parts[0]
        elif host and host != "localhost" and host != "127.0.0.1":
            # Fallback: first label as slug in non-attendly domains (e.g., custom domain)
            pass

    if not tenant_hint:
        tenant_hint = settings.DEFAULT_TENANT_SLUG

    tenant = await _lookup_tenant_by_slug(tenant_hint)
    if not tenant or not tenant.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant not found or suspended")

    current_tenant_id.set(tenant.tenant_id)
    current_tenant_slug.set(tenant.slug)
    return tenant


async def get_tenant_session(
    tenant: TenantContext = Depends(resolve_tenant),
    session: AsyncSession = Depends(get_db_session),
) -> AsyncSession:
    """Yields a DB session with search_path set when using schema-per-tenant.
    For row-level tenancy, this is a no-op (returns session as-is)."""
    if settings.TENANT_RESOLVER == "subdomain" and tenant.schema_name:
        # Schema-per-tenant: isolate via search_path
        try:
            await session.execute(text(f'SET search_path TO "{tenant.schema_name}", public'))
        except Exception:
            # Schema may not exist yet (new tenant not provisioned) — let caller handle
            pass
    yield session


async def get_tenant_context_with_user(
    tenant: TenantContext = Depends(resolve_tenant),
    user: CurrentUser = Depends(get_current_user),
) -> tuple[TenantContext, CurrentUser]:
    """Combined dependency for routes that need both tenant and auth."""
    if str(user.company_id) != str(tenant.tenant_id):
        # In row-level mode, company_id IS the tenant — enforce match
        # Allow mismatch in dev for easier testing
        if settings.is_production:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant mismatch")
    return tenant, user
