"""
Quotation business rules. No HTTP code here -- the API views and the
Django admin both call these functions, so there is exactly one
definition of how a quotation changes a booking's money.

Lock order (same everywhere in the project): booking row -> quotation
rows -> (payments / wallet rows, taken by those apps' own services).

Rules enforced here
-------------------
* Only the booking's provider can send, only after confirming (status
  "confirmed"), and never once a payment exists for the booking (a
  payment fixes the amount).
* The visit fee on a quotation is ALWAYS the booking's agreed_visit_fee
  -- the provider can't raise it after the customer booked.
* total = visit_fee + labor_charge + sum(materials).
* Commission is calculated on visit_fee + labor_charge only; materials are
  excluded (see bookings/commission.py).
* Customer accepts  -> booking price + commission are updated; payment can
  now proceed.
* Customer rejects the FIRST quotation (nothing approved yet) -> only the
  agreed visit fee is charged (pricing_mode "visit_fee_only"). If the visit
  was free, the booking is simply cancelled.
* Customer rejects a REVISION -> the earlier approved quotation stays in
  force.
* A revision more than QUOTATION_REAPPROVAL_THRESHOLD_PERCENT (default 20)
  above the first approved total needs the customer's approval again;
  anything within the threshold (or cheaper) is auto-approved.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from bookings.commission import (
    apply_quotation_pricing,
    apply_visit_fee_only,
    calculate_commission,
    commissionable_amount,
    get_commission_rate,
    void_commission,
)
from bookings.models import Booking

from .models import Quotation, QuotationMaterial

MONEY_QUANT = Decimal("0.01")
ZERO = Decimal("0.00")
MAX_TOTAL = Decimal("1000000")  # same ceiling bookings use for a quote
MAX_MATERIAL_LINES = 20
DEFAULT_REAPPROVAL_THRESHOLD = Decimal("20")

# Booking columns a quotation transition may touch.
BOOKING_PRICING_FIELDS = [
    "quoted_price",
    "materials_amount",
    "pricing_mode",
    "commission_rate",
    "commission_amount",
    "commission_status",
    "status",
    "updated_at",
]


class QuotationError(Exception):
    """A quotation rule was broken. `message` is safe to show to the user."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _q(value):
    return Decimal(value or 0).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def get_reapproval_threshold():
    raw = getattr(settings, "QUOTATION_REAPPROVAL_THRESHOLD_PERCENT", None)
    try:
        value = Decimal(str(raw)) if raw not in (None, "") else DEFAULT_REAPPROVAL_THRESHOLD
    except Exception:  # noqa: BLE001 - bad config falls back to the default
        return DEFAULT_REAPPROVAL_THRESHOLD
    return value if value >= 0 else DEFAULT_REAPPROVAL_THRESHOLD


def _active_payment_exists(booking):
    from payments.models import Payment  # lazy: payments imports this app

    return Payment.objects.filter(
        booking=booking, status__in=Payment.ACTIVE_STATUSES
    ).exists()


def _lock_booking(booking_id):
    try:
        return Booking.objects.select_for_update(of=("self",)).select_related("provider").get(
            pk=booking_id
        )
    except Booking.DoesNotExist:
        raise QuotationError("Booking not found.", 404)


# ── Provider: send ───────────────────────────────────────────────────────


@transaction.atomic
def send_quotation(*, booking_id, provider_user, labor_charge, materials, note=""):
    """
    Create a quotation for a confirmed booking.

    `materials` is a list of dicts: {name, cost, vendor?, receipt_number?,
    receipt_image?}. Returns the new Quotation (status "sent", or
    "accepted" when it is a within-threshold revision that is
    auto-approved).
    """
    booking = _lock_booking(booking_id)

    if booking.provider.user_id != provider_user.id:
        # 404, not 403: don't reveal that someone else's booking exists.
        raise QuotationError("Booking not found.", 404)
    if booking.status != Booking.STATUS_CONFIRMED:
        raise QuotationError(
            "You can only send a quotation for a booking you have confirmed "
            "and not yet completed."
        )
    if booking.pricing_mode == Booking.PRICING_VISIT_FEE_ONLY:
        raise QuotationError(
            "The customer rejected the quotation, so only the agreed visit fee applies."
        )
    if _active_payment_exists(booking):
        raise QuotationError(
            "The customer has already started or made a payment, so the price is locked."
        )

    if len(materials) > MAX_MATERIAL_LINES:
        raise QuotationError(f"A quotation can list at most {MAX_MATERIAL_LINES} materials.")

    visit_fee = _q(booking.agreed_visit_fee)
    labor = _q(labor_charge)
    material_lines = [
        {**line, "cost": _q(line["cost"])} for line in materials
    ]
    materials_cost = _q(sum((line["cost"] for line in material_lines), ZERO))
    total = _q(visit_fee + labor + materials_cost)

    if total <= 0:
        raise QuotationError("The quotation total must be greater than zero.")
    if total > MAX_TOTAL:
        raise QuotationError("The quotation total is too large.")

    # ── Commission snapshot: service part only ──────────────────────────
    rate = booking.commission_rate if booking.commission_rate is not None else get_commission_rate()
    commissionable = commissionable_amount(visit_fee, labor)
    commission, _net = calculate_commission(commissionable, rate)

    # ── The 20% rule ────────────────────────────────────────────────────
    approved = (
        Quotation.objects.select_for_update()
        .filter(booking=booking, status=Quotation.STATUS_ACCEPTED)
        .first()
    )
    baseline = None
    increase_percent = None
    requires_reapproval = False
    auto_approve = False
    if approved is not None:
        baseline = _q(approved.baseline_total or approved.total_amount)
        increase_percent = ((total - baseline) / baseline * Decimal("100")).quantize(
            MONEY_QUANT, rounding=ROUND_HALF_UP
        )
        if increase_percent > get_reapproval_threshold():
            requires_reapproval = True
        else:
            auto_approve = True

    # An unanswered quotation is replaced by this one.
    Quotation.objects.filter(booking=booking, status=Quotation.STATUS_SENT).update(
        status=Quotation.STATUS_SUPERSEDED, responded_at=timezone.now()
    )

    last_version = (
        Quotation.objects.filter(booking=booking)
        .order_by("-version")
        .values_list("version", flat=True)
        .first()
        or 0
    )

    if auto_approve:
        # Within tolerance (or cheaper): the earlier approval is replaced
        # first, so the one-accepted-per-booking constraint never trips.
        approved.status = Quotation.STATUS_SUPERSEDED
        approved.responded_at = timezone.now()
        approved.save(update_fields=["status", "responded_at"])

    quotation = Quotation.objects.create(
        booking=booking,
        version=last_version + 1,
        status=Quotation.STATUS_ACCEPTED if auto_approve else Quotation.STATUS_SENT,
        visit_fee=visit_fee,
        labor_charge=labor,
        materials_cost=materials_cost,
        total_amount=total,
        commission_rate=_q(rate),
        commissionable_amount=commissionable,
        commission_amount=commission,
        baseline_total=baseline,
        increase_percent=increase_percent,
        requires_reapproval=requires_reapproval,
        auto_approved=auto_approve,
        note=(note or "").strip(),
        created_by=provider_user,
        responded_at=timezone.now() if auto_approve else None,
    )
    QuotationMaterial.objects.bulk_create(
        [
            QuotationMaterial(
                quotation=quotation,
                name=line["name"],
                cost=line["cost"],
                vendor=line.get("vendor", ""),
                receipt_number=line.get("receipt_number", ""),
                receipt_image=line.get("receipt_image"),
            )
            for line in material_lines
        ]
    )

    if auto_approve:
        _apply_to_booking(booking, quotation)

    return quotation


def _apply_to_booking(booking, quotation):
    """Copy an approved quotation's money onto the (locked) booking."""
    apply_quotation_pricing(
        booking,
        total=quotation.total_amount,
        commissionable=quotation.commissionable_amount,
        materials=quotation.materials_cost,
        rate=quotation.commission_rate,
    )
    booking.save(update_fields=BOOKING_PRICING_FIELDS)


# ── Customer: accept / reject ────────────────────────────────────────────


def _load_for_customer(quotation_id, customer_user):
    """Lock booking, then quotation; the caller must be the booking's customer."""
    quotation = Quotation.objects.filter(pk=quotation_id).first()
    if quotation is None:
        raise QuotationError("Quotation not found.", 404)
    booking = _lock_booking(quotation.booking_id)
    if booking.user_id != customer_user.id:
        raise QuotationError("Quotation not found.", 404)
    quotation = Quotation.objects.select_for_update().get(pk=quotation_id)
    return booking, quotation


def _require_answerable(booking, quotation):
    if quotation.status != Quotation.STATUS_SENT:
        raise QuotationError(
            f"This quotation is already {quotation.get_status_display().lower()}."
        )
    if booking.status != Booking.STATUS_CONFIRMED:
        raise QuotationError("This booking is no longer open for a quotation.")
    if _active_payment_exists(booking):
        raise QuotationError("A payment already exists for this booking.")


@transaction.atomic
def accept_quotation(*, quotation_id, customer_user):
    booking, quotation = _load_for_customer(quotation_id, customer_user)
    _require_answerable(booking, quotation)

    previous = (
        Quotation.objects.select_for_update()
        .filter(booking=booking, status=Quotation.STATUS_ACCEPTED)
        .first()
    )
    baseline = quotation.total_amount
    if previous is not None:
        baseline = previous.baseline_total or previous.total_amount
        previous.status = Quotation.STATUS_SUPERSEDED
        previous.responded_at = timezone.now()
        previous.save(update_fields=["status", "responded_at"])

    quotation.status = Quotation.STATUS_ACCEPTED
    quotation.responded_at = timezone.now()
    quotation.baseline_total = baseline
    quotation.save(update_fields=["status", "responded_at", "baseline_total"])

    _apply_to_booking(booking, quotation)
    return quotation


@transaction.atomic
def reject_quotation(*, quotation_id, customer_user, reason=""):
    """
    Returns (quotation, outcome) where outcome is one of:
        "visit_fee_only"   first quotation rejected -> only the agreed
                           visit fee is charged
        "cancelled"        first quotation rejected and the visit was free
                           -> nothing to charge, booking cancelled
        "kept_previous"    a revision was rejected -> the earlier approved
                           quotation stays in force
    """
    booking, quotation = _load_for_customer(quotation_id, customer_user)
    _require_answerable(booking, quotation)

    quotation.status = Quotation.STATUS_REJECTED
    quotation.responded_at = timezone.now()
    quotation.response_note = (reason or "").strip()[:255]
    quotation.save(update_fields=["status", "responded_at", "response_note"])

    has_approved = Quotation.objects.filter(
        booking=booking, status=Quotation.STATUS_ACCEPTED
    ).exists()
    if has_approved:
        return quotation, "kept_previous"

    # Nothing was ever approved: only the agreed visit/diagnosis fee is due.
    fee = apply_visit_fee_only(booking)
    if fee <= 0:
        void_commission(booking)
        booking.status = Booking.STATUS_CANCELLED
        booking.save(update_fields=BOOKING_PRICING_FIELDS)
        return quotation, "cancelled"

    booking.save(update_fields=BOOKING_PRICING_FIELDS)
    return quotation, "visit_fee_only"


@transaction.atomic
def withdraw_quotation(*, quotation_id, provider_user):
    quotation = Quotation.objects.filter(pk=quotation_id).first()
    if quotation is None:
        raise QuotationError("Quotation not found.", 404)
    booking = _lock_booking(quotation.booking_id)
    if booking.provider.user_id != provider_user.id:
        raise QuotationError("Quotation not found.", 404)
    quotation = Quotation.objects.select_for_update().get(pk=quotation_id)
    if quotation.status != Quotation.STATUS_SENT:
        raise QuotationError("Only a quotation the customer hasn't answered can be withdrawn.")
    quotation.status = Quotation.STATUS_WITHDRAWN
    quotation.responded_at = timezone.now()
    quotation.save(update_fields=["status", "responded_at"])
    return quotation
