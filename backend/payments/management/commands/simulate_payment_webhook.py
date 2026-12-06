from django.core.management.base import BaseCommand, CommandError
from django.test import Client

from payments import config
from payments.gateways.sandbox import build_signed_request
from payments.models import Payment


class Command(BaseCommand):
    help = (
        "DEV ONLY: send a signed sandbox webhook for a payment, exercising the real "
        "/api/payments/webhooks/sandbox/ endpoint. "
        "Usage: manage.py simulate_payment_webhook <payment_reference> [--fail]"
    )

    def add_arguments(self, parser):
        parser.add_argument("reference")
        parser.add_argument("--fail", action="store_true", help="send payment.failed instead")
        parser.add_argument("--event-id", help="reuse an event id to test duplicate delivery")

    def handle(self, *args, **options):
        if not config.sandbox_allowed():
            raise CommandError("The sandbox gateway is disabled (DEBUG=False).")
        payment = Payment.objects.filter(reference=options["reference"]).first()
        if payment is None:
            raise CommandError("No such payment reference.")

        import uuid

        body, headers = build_signed_request(
            {
                "id": options["event_id"] or f"evt_{uuid.uuid4().hex}",
                "type": "payment.failed" if options["fail"] else "payment.succeeded",
                "payment_reference": payment.reference,
                "transaction_id": f"sbx_txn_{uuid.uuid4().hex[:16]}",
                "amount": str(payment.amount),
                "currency": payment.currency,
            }
        )
        response = Client().post(
            "/api/payments/webhooks/sandbox/",
            data=body,
            content_type="application/json",
            HTTP_HOST="localhost",
            **{f"HTTP_{k.upper().replace('-', '_')}": v for k, v in headers.items()},
        )
        self.stdout.write(f"{response.status_code} {response.content.decode()}")
