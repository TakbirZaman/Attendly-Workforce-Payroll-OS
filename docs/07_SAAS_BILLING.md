# SaaS Subscription Billing Architecture

See 01_ARCHITECTURE.md §13 for the narrative overview. This document covers the gateway adapter
interface and webhook handling in implementation detail.

## Gateway adapter interface

Every payment provider (Stripe for card billing globally, SSLCommerz/bKash for Bangladesh-local
rails) implements the same interface, so `Subscription` records and the billing state machine never
branch on gateway type outside this one adapter layer.

```python
# app/modules/billing/gateways/base.py
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal


@dataclass
class CheckoutSession:
    checkout_url: str
    gateway_session_id: str


@dataclass
class WebhookEvent:
    event_type: str          # normalized: 'checkout.completed' | 'payment.succeeded' | 'payment.failed' | 'subscription.cancelled'
    gateway_subscription_id: str | None
    gateway_payment_id: str | None
    amount: Decimal | None
    currency: str | None
    raw_payload: dict


class PaymentGateway(ABC):
    @abstractmethod
    async def create_checkout(
        self, tenant_id: str, plan_code: str, billing_cycle: str, success_url: str, cancel_url: str
    ) -> CheckoutSession:
        ...

    @abstractmethod
    def verify_webhook(self, headers: dict, raw_body: bytes) -> WebhookEvent:
        """Must verify signature before returning — raise on invalid signature."""
        ...

    @abstractmethod
    async def cancel_subscription(self, gateway_subscription_id: str, at_period_end: bool) -> None:
        ...
```

```python
# app/modules/billing/gateways/stripe_gateway.py
import stripe
from app.modules.billing.gateways.base import PaymentGateway, CheckoutSession, WebhookEvent
from app.core.config import settings

stripe.api_key = settings.STRIPE_SECRET_KEY


class StripeGateway(PaymentGateway):
    async def create_checkout(self, tenant_id, plan_code, billing_cycle, success_url, cancel_url):
        price_id = settings.STRIPE_PRICE_IDS[f"{plan_code}_{billing_cycle}"]
        session = stripe.checkout.Session.create(
            mode="subscription",
            line_items=[{"price": price_id, "quantity": 1}],
            success_url=success_url,
            cancel_url=cancel_url,
            client_reference_id=tenant_id,
            metadata={"tenant_id": tenant_id, "plan_code": plan_code},
        )
        return CheckoutSession(checkout_url=session.url, gateway_session_id=session.id)

    def verify_webhook(self, headers, raw_body) -> WebhookEvent:
        event = stripe.Webhook.construct_event(
            raw_body, headers.get("stripe-signature"), settings.STRIPE_WEBHOOK_SECRET
        )  # raises stripe.error.SignatureVerificationError on tampering
        obj = event["data"]["object"]
        mapping = {
            "checkout.session.completed": "checkout.completed",
            "invoice.payment_succeeded": "payment.succeeded",
            "invoice.payment_failed": "payment.failed",
            "customer.subscription.deleted": "subscription.cancelled",
        }
        return WebhookEvent(
            event_type=mapping.get(event["type"], event["type"]),
            gateway_subscription_id=obj.get("subscription") or obj.get("id"),
            gateway_payment_id=obj.get("payment_intent"),
            amount=(obj.get("amount_total") or obj.get("amount_paid") or 0) / 100,
            currency=(obj.get("currency") or "usd").upper(),
            raw_payload=obj,
        )

    async def cancel_subscription(self, gateway_subscription_id, at_period_end):
        stripe.Subscription.modify(gateway_subscription_id, cancel_at_period_end=at_period_end)
```

```python
# app/modules/billing/webhook_handler.py
from app.modules.billing.gateways.base import WebhookEvent
from app.modules.billing import repository as billing_repo


async def handle_webhook_event(db, tenant_id_hint: str | None, event: WebhookEvent) -> None:
    """Idempotent by gateway_payment_id / gateway_subscription_id — re-delivered
    webhooks (Stripe retries on non-2xx) must never double-credit a period."""
    match event.event_type:
        case "checkout.completed":
            await billing_repo.activate_subscription(db, event.gateway_subscription_id)
        case "payment.succeeded":
            invoice = await billing_repo.record_payment_and_extend_period(db, event)
            await billing_repo.generate_invoice_pdf(db, invoice.id)   # async via Celery
        case "payment.failed":
            await billing_repo.mark_past_due(db, event.gateway_subscription_id)
            await NotificationService.notify_tenant_admin(event, "payment_failed")
        case "subscription.cancelled":
            await billing_repo.mark_cancelled(db, event.gateway_subscription_id)
    await db.commit()
```

## Dunning & suspension flow (Celery beat, daily)

```python
# app/modules/billing/tasks.py
from celery import shared_task
from datetime import timedelta
from app.modules.billing import repository as billing_repo

GRACE_PERIOD_DAYS = 7

@shared_task
def run_billing_maintenance():
    expiring_soon = billing_repo.subscriptions_expiring_within(days=3)
    for sub in expiring_soon:
        NotificationService.notify_tenant_admin(sub, "renewal_reminder")

    past_due = billing_repo.subscriptions_past_due_longer_than(days=GRACE_PERIOD_DAYS)
    for sub in past_due:
        billing_repo.suspend_tenant(sub.tenant_id)      # blocks non-billing routes, see §2 resolver
        NotificationService.notify_tenant_admin(sub, "account_suspended")
```

## Tenant suspension enforcement

The tenant resolver (01_ARCHITECTURE.md §2) checks `tenant.status`. When `status == 'suspended'`,
only `/billing/*` and `/auth/*` routes are permitted — every other module route returns `402 Payment
Required` with `code: "SUBSCRIPTION_SUSPENDED"`, giving the frontend a single condition to branch on
for showing a billing-required interstitial across both the Next.js app and Flutter apps.

## Invoice numbering

`invoice_number` is generated as `{tenant.slug}-{year}-{sequential}` via a per-tenant Postgres
sequence (`CREATE SEQUENCE tenant_acme.invoice_seq`), guaranteeing gap-free-per-tenant numbering
without a global lock — a common finance/audit requirement that a naive `COUNT(*)+1` cannot
guarantee under concurrency.
