"""
Hybrid service pricing: the itemised quotation a provider sends after
accepting (confirming) a booking.

How the pieces fit together
---------------------------
  Provider profile    advertises visit_fee / hourly_rate / starting_price.
  Booking             snapshots the visit fee (agreed_visit_fee) on creation.
  Quotation (this)    visit fee + labor charge + materials, as separate
                      line items. The customer accepts or rejects it.
  Payment (payments)  online payment is only possible after acceptance.

Statuses
--------
    sent        waiting for the customer's answer
    accepted    the CURRENTLY approved quotation for the booking (at most
                one per booking)
    rejected    the customer said no
    superseded  replaced by a newer quotation (or an approved revision)
    withdrawn   the provider took it back before the customer answered

The 20% rule
------------
`baseline_total` is the total the customer FIRST approved for the booking.
A revised quotation whose total is more than QUOTATION_REAPPROVAL_THRESHOLD_PERCENT
(default 20) above that baseline has `requires_reapproval=True` and stays
`sent` until the customer accepts it again. Anything within the threshold
(or cheaper) is approved automatically (`auto_approved=True`). The baseline
never moves, so several small bumps can't add up to a big one unnoticed.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


def _receipt_upload_path(instance, filename):
    """Random file name: receipts are customer-visible but must not be guessable."""
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else "jpg"
    return f"quotation_receipts/{uuid.uuid4().hex}.{extension[:5]}"


class Quotation(models.Model):
    STATUS_SENT = "sent"
    STATUS_ACCEPTED = "accepted"
    STATUS_REJECTED = "rejected"
    STATUS_SUPERSEDED = "superseded"
    STATUS_WITHDRAWN = "withdrawn"
    STATUS_CHOICES = (
        (STATUS_SENT, "Sent to customer"),
        (STATUS_ACCEPTED, "Accepted"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_SUPERSEDED, "Superseded"),
        (STATUS_WITHDRAWN, "Withdrawn"),
    )

    booking = models.ForeignKey(
        "bookings.Booking", on_delete=models.CASCADE, related_name="quotations"
    )
    version = models.PositiveIntegerField(default=1)
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default=STATUS_SENT
    )

    # --- The three separate line items ---------------------------------
    visit_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    labor_charge = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    # Always == sum(materials.cost); stored so list queries stay cheap.
    materials_cost = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)

    # --- Commission snapshot (service part only, never materials) ------
    commission_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00")
    )
    commissionable_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00")
    )
    commission_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00")
    )

    # --- 20% re-approval bookkeeping ------------------------------------
    baseline_total = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Total the customer first approved for this booking.",
    )
    increase_percent = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
        help_text="How far above the baseline this quotation is (negative = cheaper).",
    )
    requires_reapproval = models.BooleanField(default=False)
    auto_approved = models.BooleanField(default=False)

    note = models.TextField(blank=True, default="")
    response_note = models.CharField(max_length=255, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "version"], name="quotation_booking_version_uniq"
            ),
            # One unanswered quotation per booking at a time.
            models.UniqueConstraint(
                fields=["booking"],
                condition=models.Q(status="sent"),
                name="quotation_one_sent_per_booking",
            ),
            # One approved quotation per booking at a time.
            models.UniqueConstraint(
                fields=["booking"],
                condition=models.Q(status="accepted"),
                name="quotation_one_accepted_per_booking",
            ),
            models.CheckConstraint(
                condition=models.Q(total_amount__gt=0),
                name="quotation_total_positive",
            ),
        ]
        indexes = [
            models.Index(fields=["booking", "status"], name="quotation_booking_status_idx"),
        ]

    def __str__(self):
        return f"Quotation#{self.pk} booking={self.booking_id} v{self.version} ({self.status})"


class QuotationMaterial(models.Model):
    """One material line: cost plus its receipt information."""

    quotation = models.ForeignKey(
        Quotation, on_delete=models.CASCADE, related_name="materials"
    )
    name = models.CharField(max_length=120)
    cost = models.DecimalField(
        max_digits=10, decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    vendor = models.CharField(max_length=120, blank=True, default="")
    receipt_number = models.CharField(max_length=60, blank=True, default="")
    receipt_image = models.ImageField(
        upload_to=_receipt_upload_path, blank=True, null=True
    )

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.name} ({self.cost})"
