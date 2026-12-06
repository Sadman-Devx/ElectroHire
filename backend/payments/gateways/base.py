"""
Payment gateway contract.

A gateway (SSLCommerz, bKash, Stripe, ...) is one small class that can:

  create_checkout(payment)      start a payment session for a Payment row
  verify_webhook(headers, body) authenticate a webhook call and turn it
                                into a normalized GatewayEvent
  refund(payment, refund)       return money to the customer

Everything money-related (escrow state, wallet, commission, idempotency)
lives in payments/services.py and never looks at a vendor's payload, so
adding a real gateway means writing ONE subclass of BaseGateway and
registering it in gateways/__init__.py -- nothing else changes.

Rules a real gateway implementation MUST follow:
  * verify_webhook must authenticate the caller (HMAC / signature / IP
    allow-list per the vendor's docs) and raise WebhookVerificationError
    on ANY doubt -- never return an event from an unverified request.
  * GatewayEvent.event_id must be the vendor's unique event/transaction id
    so a redelivered webhook is recognised as a duplicate.
  * Amounts must be Decimals in major units (BDT), never floats.
  * refund() must be idempotent: pass `refund.reference` to the vendor as
    the idempotency key, because a refund may be retried after a timeout.
"""

from dataclasses import dataclass, field
from decimal import Decimal

EVENT_PAYMENT_SUCCEEDED = "payment.succeeded"
EVENT_PAYMENT_FAILED = "payment.failed"
EVENT_REFUND_SUCCEEDED = "refund.succeeded"
EVENT_REFUND_FAILED = "refund.failed"


class WebhookVerificationError(Exception):
    """The webhook could not be authenticated (bad signature, stale, malformed)."""


class GatewayError(Exception):
    """The gateway refused or failed an outbound call (checkout, refund)."""


@dataclass
class CheckoutSession:
    gateway_reference: str
    checkout_url: str | None = None


@dataclass
class GatewayEvent:
    event_id: str
    type: str
    payment_reference: str = ""  # our Payment.reference
    refund_reference: str = ""  # our Refund.reference
    gateway_transaction_id: str = ""
    amount: Decimal | None = None
    currency: str = ""
    raw: dict = field(default_factory=dict)


class BaseGateway:
    name = "base"
    #: Lets the API tell the frontend whether to show the dev-only
    #: "simulate payment" controls instead of redirecting to checkout_url.
    is_sandbox = False

    def create_checkout(self, payment) -> CheckoutSession:  # pragma: no cover - interface
        raise NotImplementedError

    def verify_webhook(self, headers, body: bytes) -> GatewayEvent:  # pragma: no cover
        raise NotImplementedError

    def refund(self, payment, refund) -> str:  # pragma: no cover - interface
        """Refund `refund.amount` to the customer; return the gateway's refund id."""
        raise NotImplementedError
