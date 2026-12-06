"""
Escrow-lite payments.

The life of an online payment
-----------------------------
    initiated      checkout session created, waiting for the gateway
        |  webhook payment.succeeded (signature-verified, amount matched)
        v
    held           the platform holds the money. The provider's wallet is
        |          NOT credited yet.
        |-- customer confirms the service ----------------+
        |-- provider marked completed + 24-48h pass,      |
        |   no dispute (auto-release) ------------------- +--> released
        |-- admin releases ------------------------------ +    (wallet credited:
        |                                                      amount - commission)
        |-- customer raises a dispute / files a report --> disputed
        |        admin resolves: release | refund | split
        |-- booking cancelled / refund ------------------> refund_pending
                                                              --> refunded
    failed / cancelled   the checkout never completed

Money rules (all enforced in payments/services.py)
  * amount, commission_amount, provider_amount are SNAPSHOTS taken when the
    payment is created from the customer-approved quotation. Commission
    is never recomputed later, so it can't be calculated twice.
  * At most ONE active payment per booking (partial unique constraint).
  * A payment can be released at most once (status gate + the unique
    wallet ledger line per booking + the one-to-one `wallet_transaction`).
  * Every webhook is recorded in PaymentEvent with a unique
    (gateway, event_id), so a redelivered webhook is a no-op.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.db import models


def new_reference(prefix):
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def new_payment_reference():
    return new_reference("pay")


def new_refund_reference():
    return new_reference("ref")


class Payment(models.Model):
    STATUS_INITIATED = "initiated"
    STATUS_HELD = "held"
    STATUS_DISPUTED = "disputed"
    STATUS_REFUND_PENDING = "refund_pending"
    STATUS_RELEASED = "released"
    STATUS_REFUNDED = "refunded"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (STATUS_INITIATED, "Awaiting payment"),
        (STATUS_HELD, "Held in escrow"),
        (STATUS_DISPUTED, "Held - under dispute"),
        (STATUS_REFUND_PENDING, "Refund in progress"),
        (STATUS_RELEASED, "Released to provider"),
        (STATUS_REFUNDED, "Refunded to customer"),
        (STATUS_FAILED, "Failed"),
        (STATUS_CANCELLED, "Cancelled"),
    )

    # A booking may have only ONE payment in these statuses at a time.
    ACTIVE_STATUSES = (
        STATUS_INITIATED,
        STATUS_HELD,
        STATUS_DISPUTED,
        STATUS_REFUND_PENDING,
        STATUS_RELEASED,
    )
    # Money the platform currently holds on someone's behalf.
    ESCROW_STATUSES = (STATUS_HELD, STATUS_DISPUTED, STATUS_REFUND_PENDING)

    RELEASE_CUSTOMER = "customer_confirmed"
    RELEASE_AUTO = "auto_release"
    RELEASE_ADMIN = "admin_release"
    RELEASE_DISPUTE = "dispute_resolution"
    RELEASE_CHOICES = (
        (RELEASE_CUSTOMER, "Customer confirmed"),
        (RELEASE_AUTO, "Auto-released after the dispute window"),
        (RELEASE_ADMIN, "Released by admin"),
        (RELEASE_DISPUTE, "Dispute resolution"),
    )

    reference = models.CharField(
        max_length=40, unique=True, default=new_payment_reference, editable=False
    )
    booking = models.ForeignKey(
        "bookings.Booking", on_delete=models.PROTECT, related_name="payments"
    )
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payments_made"
    )
    provider = models.ForeignKey(
        "providers.Provider", on_delete=models.PROTECT, related_name="payments_received"
    )

    # --- Money (snapshots, see module docstring) -----------------------
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="BDT")
    commission_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    provider_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    refunded_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )

    # --- Gateway --------------------------------------------------------
    gateway = models.CharField(max_length=30)
    gateway_reference = models.CharField(max_length=100, blank=True, default="")
    gateway_transaction_id = models.CharField(max_length=100, blank=True, default="")
    checkout_url = models.TextField(blank=True, default="")

    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_INITIATED
    )

    # --- Escrow timeline -------------------------------------------------
    held_at = models.DateTimeField(null=True, blank=True)
    auto_release_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Set when the provider marks the job completed; cleared on dispute/release.",
    )
    customer_confirmed_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    release_reason = models.CharField(
        max_length=20, choices=RELEASE_CHOICES, blank=True, default=""
    )
    wallet_transaction = models.OneToOneField(
        "wallet.WalletTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="escrow_payment",
        help_text="The provider-wallet ledger line created on release (one per payment).",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            # No duplicate payments for one booking.
            models.UniqueConstraint(
                fields=["booking"],
                condition=models.Q(
                    status__in=["initiated", "held", "disputed", "refund_pending", "released"]
                ),
                name="payment_one_active_per_booking",
            ),
            # A gateway transaction can back at most one payment.
            models.UniqueConstraint(
                fields=["gateway", "gateway_transaction_id"],
                condition=~models.Q(gateway_transaction_id=""),
                name="payment_gateway_txn_uniq",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="payment_amount_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(refunded_amount__gte=0)
                & models.Q(refunded_amount__lte=models.F("amount")),
                name="payment_refunded_within_amount",
            ),
        ]
        indexes = [
            # The auto-release sweep: held + due.
            models.Index(
                fields=["status", "auto_release_at"], name="payment_status_release_idx"
            ),
            models.Index(fields=["customer", "-id"], name="payment_customer_idx"),
            models.Index(fields=["provider", "-id"], name="payment_provider_idx"),
        ]

    def __str__(self):
        return f"Payment {self.reference} ({self.status}) {self.amount} {self.currency}"


class Refund(models.Model):
    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_SUCCEEDED = "succeeded"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_SUCCEEDED, "Succeeded"),
        (STATUS_FAILED, "Failed"),
    )

    REASON_CANCELLATION = "cancellation"
    REASON_DISPUTE = "dispute"
    REASON_ADMIN = "admin"
    REASON_BOOKING_NOT_PAYABLE = "booking_not_payable"
    REASON_LATE_PAYMENT = "late_payment"
    REASON_CHOICES = (
        (REASON_CANCELLATION, "Booking cancelled"),
        (REASON_DISPUTE, "Dispute resolution"),
        (REASON_ADMIN, "Admin refund"),
        (REASON_BOOKING_NOT_PAYABLE, "Booking could not take the payment"),
        (REASON_LATE_PAYMENT, "Payment arrived after checkout ended"),
    )

    reference = models.CharField(
        max_length=40, unique=True, default=new_refund_reference, editable=False
    )
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="refunds")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=30, choices=REASON_CHOICES)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_PENDING)
    gateway_refund_id = models.CharField(max_length=100, blank=True, default="")
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    dispute = models.ForeignKey(
        "payments.Dispute", on_delete=models.SET_NULL, null=True, blank=True, related_name="refunds"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="refund_amount_positive"),
        ]
        indexes = [models.Index(fields=["status", "updated_at"], name="refund_status_idx")]

    def __str__(self):
        return f"Refund {self.reference} {self.amount} ({self.status})"


class Dispute(models.Model):
    """
    A customer's objection to a held payment. While one is open the payment
    is frozen (status "disputed", no auto-release) until an admin resolves it.
    """

    STATUS_OPEN = "open"
    STATUS_RESOLVED = "resolved"
    STATUS_CHOICES = ((STATUS_OPEN, "Open"), (STATUS_RESOLVED, "Resolved"))

    REASON_NOT_COMPLETED = "not_completed"
    REASON_POOR_QUALITY = "poor_quality"
    REASON_OVERCHARGED = "overcharged"
    REASON_NO_SHOW = "no_show"
    REASON_OTHER = "other"
    REASON_CHOICES = (
        (REASON_NOT_COMPLETED, "Work not completed"),
        (REASON_POOR_QUALITY, "Poor quality"),
        (REASON_OVERCHARGED, "Charged more than agreed"),
        (REASON_NO_SHOW, "Provider didn't show up"),
        (REASON_OTHER, "Other"),
    )

    RESOLUTION_RELEASE = "release"
    RESOLUTION_REFUND = "refund"
    RESOLUTION_PARTIAL = "partial"
    RESOLUTION_CHOICES = (
        (RESOLUTION_RELEASE, "Release full amount to provider"),
        (RESOLUTION_REFUND, "Refund full amount to customer"),
        (RESOLUTION_PARTIAL, "Split: partial refund, rest to provider"),
    )

    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="disputes")
    raised_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="disputes_raised"
    )
    report = models.OneToOneField(
        "reports.Report",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dispute",
        help_text="Set when the dispute was opened by filing a report against the provider.",
    )
    reason = models.CharField(max_length=20, choices=REASON_CHOICES)
    details = models.TextField(blank=True, default="")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_OPEN)

    resolution = models.CharField(max_length=10, choices=RESOLUTION_CHOICES, blank=True, default="")
    refund_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    admin_note = models.TextField(blank=True, default="")
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            # One open dispute per payment.
            models.UniqueConstraint(
                fields=["payment"],
                condition=models.Q(status="open"),
                name="dispute_one_open_per_payment",
            ),
        ]
        indexes = [models.Index(fields=["status", "-id"], name="dispute_status_idx")]

    def __str__(self):
        return f"Dispute#{self.pk} on {self.payment_id} ({self.status})"


class PaymentEvent(models.Model):
    """
    Every verified webhook, stored once. The unique (gateway, event_id) is
    what makes redelivery harmless; `outcome` records what we did with it
    (also the place an admin looks when an amount didn't match).
    """

    gateway = models.CharField(max_length=30)
    event_id = models.CharField(max_length=100)
    event_type = models.CharField(max_length=40)
    payment = models.ForeignKey(
        Payment, on_delete=models.SET_NULL, null=True, blank=True, related_name="events"
    )
    payload = models.JSONField(default=dict)
    outcome = models.CharField(max_length=255, blank=True, default="")
    processed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["gateway", "event_id"], name="payment_event_gateway_event_uniq"
            ),
        ]

    def __str__(self):
        return f"{self.gateway}:{self.event_id} ({self.event_type})"
