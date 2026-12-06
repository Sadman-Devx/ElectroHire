"""
Sandbox gateway: a fake provider for development and staging.

It behaves like a real gateway from the platform's point of view:
checkout creates a session, the "payment succeeded" news arrives as a
SIGNED webhook (HMAC-SHA256 over `<timestamp>.<body>`, replay-limited),
and refunds are acknowledged. Nothing here moves real money.

Webhook signature header (Stripe-style):
    X-Gateway-Signature: t=<unix-ts>,v1=<hex hmac_sha256(secret, "<t>.<raw body>")>

Use `build_signed_request()` to produce a valid call (the sandbox
endpoint and the `simulate_payment_webhook` management command both do).
"""

import hashlib
import hmac
import json
import time
import uuid
from decimal import Decimal, InvalidOperation

from .. import config
from .base import (
    BaseGateway,
    CheckoutSession,
    GatewayEvent,
    WebhookVerificationError,
)

SIGNATURE_HEADER = "X-Gateway-Signature"


def _sign(secret, timestamp, body: bytes) -> str:
    message = f"{timestamp}.".encode() + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def build_signed_request(event: dict, *, timestamp=None):
    """Returns (raw_body_bytes, {header: value}) for a valid sandbox webhook."""
    body = json.dumps(event, separators=(",", ":"), sort_keys=True).encode()
    ts = int(timestamp if timestamp is not None else time.time())
    signature = _sign(config.get_webhook_secret(), ts, body)
    return body, {SIGNATURE_HEADER: f"t={ts},v1={signature}"}


class SandboxGateway(BaseGateway):
    name = "sandbox"
    is_sandbox = True

    def create_checkout(self, payment):
        # No hosted page: the frontend shows its dev-only "simulate" panel.
        return CheckoutSession(gateway_reference=f"sbx_{uuid.uuid4().hex[:20]}", checkout_url=None)

    def verify_webhook(self, headers, body: bytes):
        raw_header = headers.get(SIGNATURE_HEADER) or headers.get(
            "HTTP_X_GATEWAY_SIGNATURE", ""
        )
        try:
            parts = dict(item.split("=", 1) for item in raw_header.split(","))
            timestamp = int(parts["t"])
            provided = parts["v1"]
        except (ValueError, KeyError):
            raise WebhookVerificationError("Malformed signature header.")

        if abs(time.time() - timestamp) > config.get_webhook_tolerance_seconds():
            raise WebhookVerificationError("Webhook timestamp outside the allowed window.")

        expected = _sign(config.get_webhook_secret(), timestamp, body)
        # Constant-time compare: no timing side channel on the signature.
        if not hmac.compare_digest(expected, provided):
            raise WebhookVerificationError("Signature mismatch.")

        try:
            payload = json.loads(body.decode())
        except ValueError:
            raise WebhookVerificationError("Body is not valid JSON.")
        if not isinstance(payload, dict) or not payload.get("id") or not payload.get("type"):
            raise WebhookVerificationError("Event is missing id/type.")

        amount = None
        if payload.get("amount") not in (None, ""):
            try:
                amount = Decimal(str(payload["amount"]))
            except InvalidOperation:
                raise WebhookVerificationError("Event amount is not a number.")

        return GatewayEvent(
            event_id=str(payload["id"])[:100],
            type=str(payload["type"]),
            payment_reference=str(payload.get("payment_reference", ""))[:40],
            refund_reference=str(payload.get("refund_reference", ""))[:40],
            gateway_transaction_id=str(payload.get("transaction_id", ""))[:100],
            amount=amount,
            currency=str(payload.get("currency", "")).upper(),
            raw=payload,
        )

    def refund(self, payment, refund):
        return f"sbx_refund_{refund.reference}"
