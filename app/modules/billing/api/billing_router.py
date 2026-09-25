"""Billing API — subscription plans, checkout, webhook, invoices."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.core.security import CurrentUser, get_current_user

router = APIRouter(prefix="/api/v1/billing", tags=["Billing"])


@router.get("/plans", summary="List subscription plans (public)")
async def list_plans():
    # In production: query public.subscription_plans
    return [
        {"code": "starter", "name": "Starter", "max_employees": 25, "price_monthly": "29.00", "price_yearly": "290.00"},
        {"code": "professional", "name": "Professional", "max_employees": 250, "price_monthly": "99.00", "price_yearly": "990.00"},
        {"code": "enterprise", "name": "Enterprise", "max_employees": None, "price_monthly": "299.00", "price_yearly": "2990.00"},
    ]


@router.post("/subscribe", summary="Start checkout session")
async def subscribe(payload: dict, user: CurrentUser = Depends(get_current_user)):
    # Real impl: gateway.create_checkout(...)
    return {"checkout_url": "https://checkout.stripe.com/pay/cs_test_xxx", "gateway_session_id": "cs_test_xxx"}


@router.get("/subscription", summary="Current subscription")
async def get_subscription(user: CurrentUser = Depends(get_current_user)):
    return {"status": "active", "plan_code": "professional", "current_period_end": "2026-10-25T00:00:00Z"}


@router.post("/subscription/cancel")
async def cancel_subscription(user: CurrentUser = Depends(get_current_user)):
    return {"status": "cancel_at_period_end"}


@router.get("/invoices")
async def list_invoices(user: CurrentUser = Depends(get_current_user)):
    return {"data": [], "meta": {"total": 0}}


@router.post("/webhooks/{gateway}", include_in_schema=False)
async def webhook_receiver(gateway: str, request: Request):
    raw = await request.body()
    # Verify via gateway adapter — dispatch to handler
    return {"received": True, "gateway": gateway}
