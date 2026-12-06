from django.core.exceptions import ImproperlyConfigured

from .. import config
from .base import BaseGateway, GatewayError, WebhookVerificationError  # noqa: F401
from .sandbox import SandboxGateway


def get_gateway(name=None) -> BaseGateway:
    """
    The configured gateway. To add a real one (SSLCommerz, bKash, ...):
    subclass BaseGateway, then add it to `_REGISTRY` below and set
    PAYMENT_GATEWAY to its name.
    """
    name = (name or config.get_gateway_name()).lower()

    if name == SandboxGateway.name:
        if not config.sandbox_allowed():
            raise ImproperlyConfigured(
                "The sandbox payment gateway is disabled when DEBUG=False. "
                "Configure a real gateway (see payments/gateways/base.py)."
            )
        return SandboxGateway()

    raise ImproperlyConfigured(f"Unknown payment gateway {name!r}.")
