"""Gateway adapter interface — Stripe / SSLCommerz / bKash swappable."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal


@dataclass
class CheckoutSession:
    checkout_url: str
    gateway_session_id: str


@dataclass
class WebhookEvent:
    event_type: str  # normalized: checkout.completed | payment.succeeded | payment.failed | subscription.cancelled
    gateway_subscription_id: str | None
    gateway_payment_id: str | None
    amount: Decimal | None
    currency: str | None
    raw_payload: dict


class PaymentGateway(ABC):
    @abstractmethod
    async def create_checkout(self, tenant_id: str, plan_code: str, billing_cycle: str, success_url: str, cancel_url: str) -> CheckoutSession:
        ...

    @abstractmethod
    def verify_webhook(self, headers: dict, raw_body: bytes) -> WebhookEvent:
        """Must verify signature before returning — raise on invalid signature."""
        ...

    @abstractmethod
    async def cancel_subscription(self, gateway_subscription_id: str, at_period_end: bool) -> None:
        ...
