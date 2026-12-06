"""
Escrow-lite settings in one place (read from Django settings; the
matching environment variables are wired up in electrohire/settings.py).

    PAYMENT_GATEWAY                 "sandbox" (default) -- see gateways/
    PAYMENT_WEBHOOK_SECRET          shared secret used to sign/verify webhooks.
                                    REQUIRED in production.
    PAYMENT_WEBHOOK_TOLERANCE_SECONDS
                                    replay window for signed webhooks (300)
    PAYMENT_AUTO_RELEASE_HOURS      hours after the provider marks the job
                                    completed before a held payment releases
                                    itself if the customer hasn't confirmed
                                    or disputed. Clamped to 24..48 (default 48).
    PAYMENT_CURRENCY                "BDT"
    PAYMENT_ALLOW_SANDBOX           allow the sandbox gateway with DEBUG=False
                                    (staging only -- never real money)
"""

import hashlib
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

MIN_AUTO_RELEASE_HOURS = 24
MAX_AUTO_RELEASE_HOURS = 48


def get_gateway_name():
    return (getattr(settings, "PAYMENT_GATEWAY", "") or "sandbox").strip().lower()


def get_currency():
    return (getattr(settings, "PAYMENT_CURRENCY", "") or "BDT").strip().upper()


def get_auto_release_hours():
    """Auto-release delay, clamped to the 24-48h window the policy allows."""
    raw = getattr(settings, "PAYMENT_AUTO_RELEASE_HOURS", None)
    try:
        hours = int(Decimal(str(raw))) if raw not in (None, "") else MAX_AUTO_RELEASE_HOURS
    except Exception:  # noqa: BLE001 - bad config falls back to the default
        hours = MAX_AUTO_RELEASE_HOURS
    return max(MIN_AUTO_RELEASE_HOURS, min(hours, MAX_AUTO_RELEASE_HOURS))


def get_webhook_tolerance_seconds():
    raw = getattr(settings, "PAYMENT_WEBHOOK_TOLERANCE_SECONDS", None)
    try:
        value = int(raw) if raw not in (None, "") else 300
    except (TypeError, ValueError):
        return 300
    return value if value > 0 else 300


def get_webhook_secret():
    """
    The webhook signing secret. In DEBUG a dev-only secret derived from
    SECRET_KEY is used when none is configured, so the sandbox works with
    zero setup. With DEBUG=False it must be set explicitly.
    """
    secret = (getattr(settings, "PAYMENT_WEBHOOK_SECRET", "") or "").strip()
    if secret:
        return secret
    if settings.DEBUG:
        return hashlib.sha256(
            ("payments-sandbox:" + settings.SECRET_KEY).encode()
        ).hexdigest()
    raise ImproperlyConfigured(
        "PAYMENT_WEBHOOK_SECRET must be set when DEBUG=False (see backend/.env.example)."
    )


def sandbox_allowed():
    return bool(settings.DEBUG or getattr(settings, "PAYMENT_ALLOW_SANDBOX", False))
