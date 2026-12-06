from django.core.management.base import BaseCommand

from payments import services


class Command(BaseCommand):
    help = (
        "Escrow auto-release sweep: releases held payments whose job is completed "
        "and whose 24-48h dispute window has passed, then retries stuck refunds. "
        "Schedule it every 5-10 minutes (cron / systemd timer). Safe to run repeatedly."
    )

    def handle(self, *args, **options):
        released, skipped = services.release_due_payments()
        refunds = services.process_pending_refunds()
        self.stdout.write(
            self.style.SUCCESS(
                f"Released {released} payment(s), skipped {skipped}; "
                f"{refunds} pending refund(s) completed."
            )
        )
