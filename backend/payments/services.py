"""
Escrow-lite business rules. No HTTP code here -- the API views, the
webhook endpoint, the Django admin and the management commands all call
these functions, so there is exactly one definition of how held money
moves (see payments/models.py for the state diagram).

Concurrency & idempotency
-------------------------
* Lock order everywhere in the project: booking row -> payment row ->
  (wallet row, taken inside wallet.services). Every function that moves
  money runs in transaction.atomic() and takes those locks first
  (select_for_update), then re-checks the status it expects.
  (SQLite ignores row locks; use PostgreSQL in production -- see README.)
* A payment is released at most once: status gate (HELD/DISPUTED only),
  `released_at`/`wallet_transaction` guards, the wallet's unique
  (booking, online_earning) ledger line, and the OneToOne on
  Payment.wallet_transaction.
* Commission is never recomputed here: it is the snapshot taken when the
  payment was created, cross-checked against the booking at release.
* Webhooks are stored in PaymentEvent with unique (gateway, event_id); a
  redelivered event returns "duplicate" and changes nothing.
* Network calls to the gateway (checkout, refund) NEVER happen while a
  database lock is held: refunds are recorded as PENDING inside the
  transaction and executed after it commits (transaction.on_commit), with
  `refund.reference` as the idempotency key a real gateway must honour.
"""

import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from bookings.commission import COMMISSION_UPDATE_FIELDS, void_commission
from bookings.models import Booking
from quotations.models import Quotation
from wallet.models import WalletTransaction
from wallet.services import WalletError, post_online_earning

from . import config
from .gateways import get_gateway
from .gateways.base import (
    EVENT_PAYMENT_FAILED,
    EVENT_PAYMENT_SUCCEEDED,
    EVENT_REFUND_FAILED,
    EVENT_REFUND_SUCCEEDED,
)
from .gateways.sandbox import build_signed_request
from .models import Dispute, Payment, PaymentEvent, Refund

logger = logging.getLogger(__name__)

MONEY_QUANT = Decimal("0.01")
ZERO = Decimal("0.00")
STALE_REFUND_MINUTES = 15


class PaymentError(Exception):
    """A payment rule was broken. `message` is safe to show to the user."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _q(value):
    return Decimal(value or 0).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


# ── Locking helpers ──────────────────────────────────────────────────────


def _lock_booking_and_payment(payment_id):
    """booking row -> payment row, in the project-wide lock order."""
    payment = Payment.objects.filter(pk=payment_id).first()
    if payment is None:
        raise PaymentError("Payment not found.", 404)
    booking = Booking.objects.select_for_update().get(pk=payment.booking_id)
    payment = Payment.objects.select_for_update().get(pk=payment_id)
    return booking, payment


def _require_staff(user):
    if user is None or not getattr(user, "is_staff", False) or not user.is_active:
        raise PaymentError("Only staff can do this.", 403)


# ── 1. Customer starts a payment ─────────────────────────────────────────


def initiate_payment(*, booking_id, customer):
    """
    Create (or return the still-open) online payment for a booking.

    The amount is ALWAYS taken from the booking's approved price on the
    server -- a client can never choose what to pay. Allowed only when the
    customer has accepted the quotation (or the visit-fee-only outcome
    applies) and the job isn't completed yet.
    """
    created = False
    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(pk=booking_id).first()
        if booking is None or booking.user_id != customer.id:
            raise PaymentError("Booking not found.", 404)

        if booking.status != Booking.STATUS_CONFIRMED:
            raise PaymentError(
                "You can pay online while the booking is confirmed and the job isn't completed yet."
            )
        if booking.pricing_mode not in (
            Booking.PRICING_QUOTATION,
            Booking.PRICING_VISIT_FEE_ONLY,
        ):
            raise PaymentError(
                "Online payment opens once you accept the provider's quotation."
            )
        if Quotation.objects.filter(booking=booking, status=Quotation.STATUS_SENT).exists():
            raise PaymentError("Please accept or reject the pending quotation first.")
        if booking.quoted_price is None or _q(booking.quoted_price) <= 0:
            raise PaymentError("This booking has no payable amount.")
        if WalletTransaction.objects.filter(
            booking=booking, entry_type__in=WalletTransaction.PER_BOOKING_ENTRIES
        ).exists():
            raise PaymentError("This booking has already been settled.", 409)

        existing = (
            Payment.objects.select_for_update()
            .filter(booking=booking, status__in=Payment.ACTIVE_STATUSES)
            .first()
        )
        if existing is not None:
            if existing.status != Payment.STATUS_INITIATED:
                raise PaymentError("This booking has already been paid.", 409)
            payment = existing
        else:
            gateway = get_gateway()
            amount = _q(booking.quoted_price)
            commission = _q(booking.commission_amount)
            if commission > amount:
                raise PaymentError("Invalid commission on this booking.", 409)
            try:
                payment = Payment.objects.create(
                    booking=booking,
                    customer=customer,
                    provider_id=booking.provider_id,
                    amount=amount,
                    currency=config.get_currency(),
                    commission_amount=commission,
                    provider_amount=_q(amount - commission),
                    gateway=gateway.name,
                )
            except IntegrityError:
                raise PaymentError("A payment already exists for this booking.", 409)
            created = True

    # Phase 2 -- outside the transaction: no lock is held during the network call.
    if created or not payment.gateway_reference:
        try:
            session = get_gateway(payment.gateway).create_checkout(payment)
        except Exception:  # noqa: BLE001 - any gateway failure must close the payment
            logger.exception("Gateway checkout failed for payment %s", payment.reference)
            Payment.objects.filter(pk=payment.pk, status=Payment.STATUS_INITIATED).update(
                status=Payment.STATUS_FAILED, updated_at=timezone.now()
            )
            raise PaymentError("Could not start the payment. Please try again.", 502)
        Payment.objects.filter(pk=payment.pk, status=Payment.STATUS_INITIATED).update(
            gateway_reference=session.gateway_reference,
            checkout_url=session.checkout_url or "",
            updated_at=timezone.now(),
        )
        payment.refresh_from_db()
    return payment


@transaction.atomic
def cancel_payment(*, payment_id, customer):
    """Customer abandons a checkout that hasn't been paid yet."""
    booking, payment = _lock_booking_and_payment(payment_id)
    if payment.customer_id != customer.id:
        raise PaymentError("Payment not found.", 404)
    if payment.status == Payment.STATUS_CANCELLED:
        return payment
    if payment.status != Payment.STATUS_INITIATED:
        raise PaymentError("Only an unpaid checkout can be cancelled.", 409)
    payment.status = Payment.STATUS_CANCELLED
    payment.save(update_fields=["status", "updated_at"])
    return payment


# ── 2. Gateway webhooks ──────────────────────────────────────────────────


def process_gateway_event(gateway_name, event):
    """
    Apply one VERIFIED gateway event. Returns a short outcome string.
    Safe to call any number of times with the same event.

    Business-rule problems (unknown payment, amount mismatch...) are
    recorded in PaymentEvent.outcome and return normally -- the gateway
    should not retry those. Unexpected exceptions propagate so the
    gateway retries; the whole step is one transaction, so a retry starts
    clean.
    """
    with transaction.atomic():
        record, created = PaymentEvent.objects.get_or_create(
            gateway=gateway_name,
            event_id=event.event_id,
            defaults={"event_type": event.type, "payload": event.raw},
        )
        if not created and record.processed:
            return "duplicate"

        if event.type == EVENT_PAYMENT_SUCCEEDED:
            outcome = _on_payment_succeeded(gateway_name, event, record)
        elif event.type == EVENT_PAYMENT_FAILED:
            outcome = _on_payment_failed(gateway_name, event, record)
        elif event.type in (EVENT_REFUND_SUCCEEDED, EVENT_REFUND_FAILED):
            outcome = _on_refund_event(event)
        else:
            outcome = "ignored_event_type"

        record.outcome = outcome[:255]
        record.processed = True
        record.save(update_fields=["outcome", "processed", "payment"])
        return outcome


def _on_payment_succeeded(gateway_name, event, record):
    payment = Payment.objects.filter(
        reference=event.payment_reference, gateway=gateway_name
    ).first()
    if payment is None:
        logger.warning("Webhook for unknown payment %r", event.payment_reference)
        return "unknown_payment"

    booking, payment = _lock_booking_and_payment(payment.pk)
    record.payment = payment

    # Already captured (or further along): a second success notice is a no-op.
    if payment.status in (
        Payment.STATUS_HELD,
        Payment.STATUS_DISPUTED,
        Payment.STATUS_REFUND_PENDING,
        Payment.STATUS_RELEASED,
        Payment.STATUS_REFUNDED,
    ):
        return "already_captured"

    # Never trust the notice blindly: the money that arrived must be exactly
    # what we asked for. Otherwise leave the payment untouched for review.
    if (
        event.amount is None
        or _q(event.amount) != payment.amount
        or (event.currency and event.currency != payment.currency)
    ):
        logger.error(
            "Amount/currency mismatch on payment %s: expected %s %s, got %s %s",
            payment.reference, payment.amount, payment.currency, event.amount, event.currency,
        )
        return "amount_mismatch_needs_review"

    txn_id = event.gateway_transaction_id or event.event_id
    if (
        Payment.objects.filter(gateway=gateway_name, gateway_transaction_id=txn_id)
        .exclude(pk=payment.pk)
        .exists()
    ):
        return "duplicate_transaction_id_needs_review"

    now = timezone.now()

    # Money arrived for a checkout we had already closed: record it, give it back.
    if payment.status in (Payment.STATUS_FAILED, Payment.STATUS_CANCELLED):
        payment.gateway_transaction_id = txn_id
        payment.save(update_fields=["gateway_transaction_id", "updated_at"])
        _create_refund_locked(payment, payment.amount, Refund.REASON_LATE_PAYMENT)
        return "late_payment_refund_started"

    ledger_exists = WalletTransaction.objects.filter(
        booking=booking, entry_type__in=WalletTransaction.PER_BOOKING_ENTRIES
    ).exists()
    payable = (
        booking.status == Booking.STATUS_CONFIRMED
        and booking.quoted_price is not None
        and _q(booking.quoted_price) == payment.amount
        and not ledger_exists
    )

    payment.status = Payment.STATUS_HELD
    payment.held_at = now
    payment.gateway_transaction_id = txn_id
    payment.save(update_fields=["status", "held_at", "gateway_transaction_id", "updated_at"])

    if not payable:
        # e.g. the job was cancelled, or settled in cash, while the customer
        # was paying: the money is real, so it goes straight back.
        _start_full_refund_locked(payment, Refund.REASON_BOOKING_NOT_PAYABLE)
        return "captured_then_refund_started"

    # Flag the job as paid online (only the platform may do this). The
    # provider's wallet is NOT credited until release.
    booking.payment_method = Booking.PAYMENT_ONLINE
    booking.save(update_fields=["payment_method", "updated_at"])
    return "held"


def _on_payment_failed(gateway_name, event, record):
    payment = Payment.objects.filter(
        reference=event.payment_reference, gateway=gateway_name
    ).first()
    if payment is None:
        return "unknown_payment"
    _booking, payment = _lock_booking_and_payment(payment.pk)
    record.payment = payment
    if payment.status != Payment.STATUS_INITIATED:
        return "ignored_not_initiated"
    payment.status = Payment.STATUS_FAILED
    payment.save(update_fields=["status", "updated_at"])
    return "failed"


def _on_refund_event(event):
    refund = Refund.objects.filter(reference=event.refund_reference).first()
    if refund is None:
        return "unknown_refund"
    success = event.type == EVENT_REFUND_SUCCEEDED
    _complete_refund(
        refund.pk,
        success=success,
        gateway_refund_id=event.gateway_transaction_id,
        failure_reason="" if success else "Gateway reported the refund failed.",
    )
    return "refund_succeeded" if success else "refund_failed"


# ── 3. Release (provider gets paid) ──────────────────────────────────────


def _release_locked(
    booking,
    payment,
    *,
    reason,
    expected_status,
    retained_amount=None,
    retained_commission=None,
):
    """
    Credit the provider's wallet with (amount - commission) and mark the
    payment released. Caller holds the booking and payment locks and is
    inside transaction.atomic().

    `retained_*` are only used by a split dispute resolution: the part of
    the payment the provider keeps, and the proportional commission on it.
    """
    if (
        payment.status != expected_status
        or payment.released_at is not None
        or payment.wallet_transaction_id is not None
    ):
        raise PaymentError("This payment can't be released.", 409)

    # The booking's price and commission must still be exactly what was paid:
    # this is what stops a commission being calculated a second time on a
    # different number.
    if (
        _q(booking.quoted_price) != payment.amount
        or _q(booking.commission_amount) != payment.commission_amount
    ):
        logger.error("Pricing drift on payment %s; release refused", payment.reference)
        raise PaymentError(
            "The booking's price changed after payment. This needs manual review.", 409
        )

    # An online-earning ledger line we did not create means this booking was
    # credited another way; never credit it twice.
    if WalletTransaction.objects.filter(
        booking=booking, entry_type=WalletTransaction.ENTRY_ONLINE_EARNING
    ).exists():
        raise PaymentError("This booking was already credited. Manual review needed.", 409)

    if retained_amount is not None:
        # Split resolution: the provider keeps only `retained_amount`.
        booking.quoted_price = _q(retained_amount)
        booking.commission_amount = _q(retained_commission)
        payment.commission_amount = _q(retained_commission)
        payment.provider_amount = _q(retained_amount - retained_commission)

    try:
        entry = post_online_earning(booking)
    except WalletError as exc:
        raise PaymentError(str(exc), 409)

    booking.save(update_fields=["updated_at", *COMMISSION_UPDATE_FIELDS])

    payment.status = Payment.STATUS_RELEASED
    payment.released_at = timezone.now()
    payment.release_reason = reason
    payment.wallet_transaction = entry
    payment.auto_release_at = None
    payment.save(
        update_fields=[
            "status",
            "released_at",
            "release_reason",
            "wallet_transaction",
            "auto_release_at",
            "commission_amount",
            "provider_amount",
            "customer_confirmed_at",
            "updated_at",
        ]
    )
    return payment


def customer_confirm_payment(*, payment_id, customer):
    """The customer confirms the service was completed -> release now."""
    with transaction.atomic():
        booking, payment = _lock_booking_and_payment(payment_id)
        if payment.customer_id != customer.id:
            raise PaymentError("Payment not found.", 404)

        # Double click / retry: already released because of this confirmation.
        if (
            payment.status == Payment.STATUS_RELEASED
            and payment.release_reason == Payment.RELEASE_CUSTOMER
        ):
            return payment
        if payment.status == Payment.STATUS_DISPUTED:
            raise PaymentError("This payment is under dispute; our team will resolve it.", 409)
        if payment.status != Payment.STATUS_HELD:
            raise PaymentError("This payment isn't waiting for your confirmation.", 409)
        if booking.status != Booking.STATUS_COMPLETED:
            raise PaymentError("The provider hasn't marked the job as completed yet.", 409)

        payment.customer_confirmed_at = timezone.now()
        return _release_locked(
            booking,
            payment,
            reason=Payment.RELEASE_CUSTOMER,
            expected_status=Payment.STATUS_HELD,
        )


def on_booking_completed(booking):
    """
    The provider marked the job completed (booking row is locked by the
    caller): start the auto-release clock on a payment the customer
    already made. No-op for cash jobs.
    """
    payment = (
        Payment.objects.select_for_update()
        .filter(booking=booking, status=Payment.STATUS_HELD)
        .first()
    )
    if payment is None:
        return None
    started = booking.completed_at or timezone.now()
    payment.auto_release_at = started + timedelta(hours=config.get_auto_release_hours())
    payment.save(update_fields=["auto_release_at", "updated_at"])
    return payment


def release_due_payments(*, now=None, limit=200):
    """
    Auto-release sweep (run every few minutes by cron -- see the
    `release_due_payments` management command). Releases HELD payments
    whose booking is completed and whose 24-48h window passed with no
    dispute. Each payment is its own transaction, so one bad row never
    blocks the rest. Returns (released, skipped_or_failed).
    """
    now = now or timezone.now()
    due_ids = list(
        Payment.objects.filter(
            status=Payment.STATUS_HELD,
            auto_release_at__isnull=False,
            auto_release_at__lte=now,
        )
        .order_by("auto_release_at")
        .values_list("pk", flat=True)[:limit]
    )
    released = skipped = 0
    for payment_id in due_ids:
        try:
            with transaction.atomic():
                booking, payment = _lock_booking_and_payment(payment_id)
                # Re-check under the lock: a dispute or confirmation may have won the race.
                if (
                    payment.status != Payment.STATUS_HELD
                    or payment.auto_release_at is None
                    or payment.auto_release_at > now
                    or booking.status != Booking.STATUS_COMPLETED
                ):
                    skipped += 1
                    continue
                _release_locked(
                    booking,
                    payment,
                    reason=Payment.RELEASE_AUTO,
                    expected_status=Payment.STATUS_HELD,
                )
            released += 1
        except (PaymentError, WalletError) as exc:
            skipped += 1
            logger.error("Auto-release of payment %s failed: %s", payment_id, exc)
    return released, skipped


# ── 4. Disputes ──────────────────────────────────────────────────────────


def _open_dispute_locked(payment, user, reason, details, report=None):
    """Freeze a HELD payment behind a new open dispute. Locks already held."""
    dispute = Dispute.objects.create(
        payment=payment,
        raised_by=user,
        report=report,
        reason=reason,
        details=(details or "").strip(),
    )
    payment.status = Payment.STATUS_DISPUTED
    payment.auto_release_at = None
    payment.save(update_fields=["status", "auto_release_at", "updated_at"])
    return dispute


def raise_dispute(*, payment_id, customer, reason, details=""):
    """
    The customer objects to a held payment. Allowed only while the money is
    still held (before release). Returns (dispute, created); raising it
    twice just returns the open one.
    """
    with transaction.atomic():
        _booking, payment = _lock_booking_and_payment(payment_id)
        if payment.customer_id != customer.id:
            raise PaymentError("Payment not found.", 404)

        if payment.status == Payment.STATUS_DISPUTED:
            existing = payment.disputes.filter(status=Dispute.STATUS_OPEN).first()
            if existing is not None:
                return existing, False
        if payment.status != Payment.STATUS_HELD:
            raise PaymentError(
                "Only a payment still held in escrow can be disputed. "
                "Once it has been released, please contact support.",
                409,
            )
        return _open_dispute_locked(payment, customer, reason, details), True


def open_disputes_for_report(report):
    """
    Called when a report is filed. A customer reporting a provider freezes
    every payment they currently have held with that provider, so the
    money can't auto-release while the report is being looked at.
    Returns the disputes opened (usually 0 or 1). Run it inside the same
    transaction as the report's creation.
    """
    if report.reported_type != "provider":
        return []

    held_ids = list(
        Payment.objects.filter(
            customer=report.reported_by,
            provider_id=report.reported_id,
            status=Payment.STATUS_HELD,
        ).values_list("pk", flat=True)
    )
    disputes = []
    for payment_id in held_ids:
        _booking, payment = _lock_booking_and_payment(payment_id)
        if payment.status != Payment.STATUS_HELD:
            continue
        disputes.append(
            _open_dispute_locked(
                payment,
                report.reported_by,
                Dispute.REASON_OTHER,
                f"Report #{report.pk} ({report.reason}): {report.details}".strip(),
                # Dispute.report is one-to-one: only the first one links it.
                report=report if not disputes else None,
            )
        )
    return disputes


def resolve_dispute(*, dispute_id, admin_user, resolution, refund_amount=None, admin_note=""):
    """
    Admin settles an open dispute:
        release  all of it goes to the provider (minus commission)
        refund   all of it goes back to the customer
        partial  `refund_amount` goes back, the rest is released to the
                 provider with commission scaled to what they keep
    """
    _require_staff(admin_user)

    with transaction.atomic():
        dispute = Dispute.objects.filter(pk=dispute_id).first()
        if dispute is None:
            raise PaymentError("Dispute not found.", 404)
        booking, payment = _lock_booking_and_payment(dispute.payment_id)
        dispute = Dispute.objects.select_for_update().get(pk=dispute_id)

        if dispute.status != Dispute.STATUS_OPEN or payment.status != Payment.STATUS_DISPUTED:
            raise PaymentError("This dispute has already been resolved.", 409)

        refunded = ZERO
        if resolution == Dispute.RESOLUTION_RELEASE:
            _release_locked(
                booking,
                payment,
                reason=Payment.RELEASE_DISPUTE,
                expected_status=Payment.STATUS_DISPUTED,
            )
        elif resolution == Dispute.RESOLUTION_REFUND:
            refunded = payment.amount
            _start_full_refund_locked(
                payment, Refund.REASON_DISPUTE, requested_by=admin_user, dispute=dispute
            )
        elif resolution == Dispute.RESOLUTION_PARTIAL:
            refunded = _q(refund_amount)
            if refunded <= 0 or refunded >= payment.amount:
                raise PaymentError(
                    "For a split, the refund must be more than 0 and less than the full amount."
                )
            retained = _q(payment.amount - refunded)
            # Commission scales with what the provider actually keeps.
            retained_commission = min(
                _q(payment.commission_amount * retained / payment.amount), retained
            )
            _release_locked(
                booking,
                payment,
                reason=Payment.RELEASE_DISPUTE,
                expected_status=Payment.STATUS_DISPUTED,
                retained_amount=retained,
                retained_commission=retained_commission,
            )
            _create_refund_locked(
                payment,
                refunded,
                Refund.REASON_DISPUTE,
                requested_by=admin_user,
                dispute=dispute,
            )
        else:
            raise PaymentError("Unknown resolution.")

        dispute.status = Dispute.STATUS_RESOLVED
        dispute.resolution = resolution
        dispute.refund_amount = refunded
        dispute.admin_note = (admin_note or "").strip()
        dispute.resolved_by = admin_user
        dispute.resolved_at = timezone.now()
        dispute.save()

        if dispute.report_id:
            from reports.models import Report  # lazy: keep import graph one-way

            Report.objects.filter(pk=dispute.report_id).update(status=Report.STATUS_RESOLVED)
        return dispute


# ── 5. Admin actions on a payment ────────────────────────────────────────


def admin_release_payment(*, payment_id, admin_user):
    """Admin releases a HELD payment early (disputed ones go through resolve_dispute)."""
    _require_staff(admin_user)
    with transaction.atomic():
        booking, payment = _lock_booking_and_payment(payment_id)
        if payment.status != Payment.STATUS_HELD:
            raise PaymentError("Only a payment that is held (not disputed) can be released.", 409)
        return _release_locked(
            booking,
            payment,
            reason=Payment.RELEASE_ADMIN,
            expected_status=Payment.STATUS_HELD,
        )


def admin_refund_payment(*, payment_id, admin_user):
    """Admin refunds a HELD payment to the customer in full."""
    _require_staff(admin_user)
    with transaction.atomic():
        _booking, payment = _lock_booking_and_payment(payment_id)
        if payment.status != Payment.STATUS_HELD:
            raise PaymentError("Only a payment that is held (not disputed) can be refunded.", 409)
        return _start_full_refund_locked(
            payment, Refund.REASON_ADMIN, requested_by=admin_user
        )


# ── 6. Booking cancellation ──────────────────────────────────────────────


def assert_booking_cancellable(booking):
    """
    Raise PaymentError if a payment state forbids cancelling this booking.
    Call BEFORE changing anything on the booking.
    """
    states = set(
        Payment.objects.filter(
            booking=booking,
            status__in=(Payment.STATUS_DISPUTED, Payment.STATUS_REFUND_PENDING),
        ).values_list("status", flat=True)
    )
    if Payment.STATUS_DISPUTED in states:
        raise PaymentError(
            "This booking's payment is under dispute. Our team will resolve it.", 409
        )
    if Payment.STATUS_REFUND_PENDING in states:
        raise PaymentError("A refund is already in progress for this booking.", 409)


def handle_booking_cancelled(booking):
    """
    The customer cancelled (booking row locked by the caller, inside
    transaction.atomic()). An unpaid checkout is cancelled; money already
    held is refunded in full -- the gateway refund runs after commit.
    """
    for payment in Payment.objects.select_for_update().filter(
        booking=booking,
        status__in=(Payment.STATUS_INITIATED, Payment.STATUS_HELD),
    ):
        if payment.status == Payment.STATUS_INITIATED:
            payment.status = Payment.STATUS_CANCELLED
            payment.save(update_fields=["status", "updated_at"])
        else:
            _start_full_refund_locked(
                payment, Refund.REASON_CANCELLATION, requested_by=booking.user
            )


# ── 7. Refunds ───────────────────────────────────────────────────────────


def _create_refund_locked(payment, amount, reason, requested_by=None, dispute=None):
    """
    Record a refund as PENDING (payment row is locked, we're inside
    transaction.atomic()); the gateway call runs after the transaction
    commits. Refuses to refund more than was paid.
    """
    assert transaction.get_connection().in_atomic_block, "refunds are recorded inside a transaction"
    amount = _q(amount)
    if amount <= 0:
        raise PaymentError("Refund amount must be greater than zero.")

    already = payment.refunds.exclude(status=Refund.STATUS_FAILED).aggregate(
        total=Sum("amount")
    )["total"] or ZERO
    if _q(already) + amount > payment.amount:
        raise PaymentError("A refund can't be more than the amount paid.", 409)

    refund = Refund.objects.create(
        payment=payment,
        amount=amount,
        reason=reason,
        requested_by=requested_by,
        dispute=dispute,
    )
    refund_id = refund.pk
    transaction.on_commit(lambda: execute_refund(refund_id))
    return refund


def _start_full_refund_locked(payment, reason, requested_by=None, dispute=None):
    """HELD/DISPUTED -> REFUND_PENDING and queue a refund of whatever is left."""
    if payment.status not in (Payment.STATUS_HELD, Payment.STATUS_DISPUTED):
        raise PaymentError("This payment can't be refunded.", 409)
    remaining = _q(payment.amount - payment.refunded_amount)
    payment.status = Payment.STATUS_REFUND_PENDING
    payment.auto_release_at = None
    payment.save(update_fields=["status", "auto_release_at", "updated_at"])
    return _create_refund_locked(payment, remaining, reason, requested_by, dispute)


def execute_refund(refund_id):
    """
    Send one PENDING refund to the gateway. Claims the row first (one
    atomic UPDATE) so two workers can't both call the gateway, then calls
    the gateway with NO database lock held. Returns True if it succeeded.
    """
    claimed = Refund.objects.filter(pk=refund_id, status=Refund.STATUS_PENDING).update(
        status=Refund.STATUS_PROCESSING, updated_at=timezone.now()
    )
    if not claimed:
        return False

    refund = Refund.objects.select_related("payment").get(pk=refund_id)
    try:
        gateway_refund_id = get_gateway(refund.payment.gateway).refund(refund.payment, refund)
    except Exception as exc:  # noqa: BLE001 - recorded, admin can retry
        logger.exception("Gateway refund failed for %s", refund.reference)
        _complete_refund(refund_id, success=False, failure_reason=str(exc)[:255] or "Gateway error")
        return False

    _complete_refund(refund_id, success=True, gateway_refund_id=gateway_refund_id)
    return True


def _complete_refund(refund_id, *, success, gateway_refund_id="", failure_reason=""):
    """Record a refund's final result. Idempotent."""
    with transaction.atomic():
        refund = Refund.objects.get(pk=refund_id)
        booking, payment = _lock_booking_and_payment(refund.payment_id)
        refund = Refund.objects.select_for_update().get(pk=refund_id)

        if refund.status == Refund.STATUS_SUCCEEDED:
            return refund  # redelivered notice / double call

        if not success:
            if refund.status in (Refund.STATUS_PENDING, Refund.STATUS_PROCESSING):
                refund.status = Refund.STATUS_FAILED
                refund.failure_reason = failure_reason[:255]
                refund.save(update_fields=["status", "failure_reason", "updated_at"])
            return refund

        refund.status = Refund.STATUS_SUCCEEDED
        refund.gateway_refund_id = (gateway_refund_id or "")[:100]
        refund.failure_reason = ""
        refund.completed_at = timezone.now()
        refund.save(
            update_fields=["status", "gateway_refund_id", "failure_reason", "completed_at", "updated_at"]
        )

        payment.refunded_amount = _q(payment.refunded_amount + refund.amount)
        fields = ["refunded_amount", "updated_at"]
        if (
            payment.status == Payment.STATUS_REFUND_PENDING
            and payment.refunded_amount >= payment.amount
        ):
            payment.status = Payment.STATUS_REFUNDED
            fields.append("status")
            _after_full_refund(booking)
        payment.save(update_fields=fields)
        return refund


def _after_full_refund(booking):
    """The customer got everything back: the provider earned nothing."""
    void_commission(booking)
    update_fields = ["updated_at", *COMMISSION_UPDATE_FIELDS]
    if booking.status == Booking.STATUS_CONFIRMED:
        booking.status = Booking.STATUS_CANCELLED
        update_fields.append("status")
    booking.save(update_fields=update_fields)


def retry_refund(*, refund_id, admin_user):
    """Admin re-sends a FAILED refund (the gateway is given the same idempotency key)."""
    _require_staff(admin_user)
    updated = Refund.objects.filter(pk=refund_id, status=Refund.STATUS_FAILED).update(
        status=Refund.STATUS_PENDING, updated_at=timezone.now()
    )
    if not updated:
        raise PaymentError("Only a failed refund can be retried.", 409)
    return execute_refund(refund_id)


def process_pending_refunds(*, limit=100):
    """
    Safety net (cron): pick up refunds whose post-commit call never ran
    (process crashed) -- PENDING ones, and PROCESSING ones stuck for more
    than STALE_REFUND_MINUTES. Returns how many succeeded.
    """
    stale_before = timezone.now() - timedelta(minutes=STALE_REFUND_MINUTES)
    Refund.objects.filter(
        status=Refund.STATUS_PROCESSING, updated_at__lt=stale_before
    ).update(status=Refund.STATUS_PENDING, updated_at=timezone.now())

    ids = list(
        Refund.objects.filter(status=Refund.STATUS_PENDING)
        .order_by("id")
        .values_list("pk", flat=True)[:limit]
    )
    return sum(1 for refund_id in ids if execute_refund(refund_id))


# ── 8. Sandbox helper (dev / staging only) ───────────────────────────────


def simulate_sandbox_event(payment, outcome):
    """
    Push a correctly SIGNED fake gateway event through exactly the same
    verify -> process path a real webhook takes. `outcome` is "success"
    or "failure". Only the sandbox gateway supports this.
    """
    import uuid

    gateway = get_gateway(payment.gateway)
    if not gateway.is_sandbox:
        raise PaymentError("Simulation is only available with the sandbox gateway.", 400)

    body, headers = build_signed_request(
        {
            "id": f"evt_{uuid.uuid4().hex}",
            "type": EVENT_PAYMENT_SUCCEEDED if outcome == "success" else EVENT_PAYMENT_FAILED,
            "payment_reference": payment.reference,
            "transaction_id": f"sbx_txn_{uuid.uuid4().hex[:16]}",
            "amount": str(payment.amount),
            "currency": payment.currency,
        }
    )
    event = gateway.verify_webhook(headers, body)
    return process_gateway_event(gateway.name, event)


# ── 9. Admin overview ────────────────────────────────────────────────────


def escrow_totals():
    """{status: total_amount} for the admin summary banner."""
    rows = Payment.objects.values("status").annotate(total=Sum("amount"))
    return {row["status"]: _q(row["total"]) for row in rows}
