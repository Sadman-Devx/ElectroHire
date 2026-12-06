from decimal import Decimal

from django import forms
from django.contrib import admin, messages

from . import services
from .models import Dispute, Payment, PaymentEvent, Refund


class _ReadOnlyAdmin(admin.ModelAdmin):
    """Money records are never edited by hand: everything goes through services."""

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RefundInline(admin.TabularInline):
    model = Refund
    extra = 0
    can_delete = False
    fields = ("reference", "amount", "reason", "status", "gateway_refund_id", "failure_reason", "created_at")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class DisputeInline(admin.TabularInline):
    model = Dispute
    extra = 0
    can_delete = False
    show_change_link = True
    fields = ("id", "reason", "status", "resolution", "refund_amount", "created_at")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(_ReadOnlyAdmin):
    """
    Escrow monitor: held / disputed / refund-pending / released / refunded.
    Actions release or refund HELD payments through payments.services (the
    same code paths the API uses), so every safeguard still applies.
    Disputed payments are settled on the Dispute page.
    """

    list_display = (
        "reference", "booking", "customer", "provider", "amount", "commission_amount",
        "provider_amount", "refunded_amount", "status", "auto_release_at", "created_at",
    )
    list_filter = ("status", "gateway", "release_reason")
    search_fields = (
        "reference", "gateway_transaction_id",
        "customer__name", "customer__email", "provider__user__name",
    )
    date_hierarchy = "created_at"
    list_select_related = ("booking", "customer", "provider__user")
    inlines = [DisputeInline, RefundInline]
    actions = ("release_selected", "refund_selected")

    def changelist_view(self, request, extra_context=None):
        if request.method == "GET":
            totals = services.escrow_totals()
            zero = Decimal("0.00")
            held = totals.get(Payment.STATUS_HELD, zero)
            disputed = totals.get(Payment.STATUS_DISPUTED, zero)
            pending_refund = totals.get(Payment.STATUS_REFUND_PENDING, zero)
            self.message_user(
                request,
                f"Held: {held:.2f} | Under dispute: {disputed:.2f} | "
                f"Refund in progress: {pending_refund:.2f} | "
                f"Released: {totals.get(Payment.STATUS_RELEASED, zero):.2f} | "
                f"Refunded: {totals.get(Payment.STATUS_REFUNDED, zero):.2f}",
                level=messages.INFO,
            )
        return super().changelist_view(request, extra_context)

    def _run(self, request, queryset, func, verb):
        done = 0
        for payment_id in queryset.values_list("pk", flat=True):
            try:
                func(payment_id=payment_id, admin_user=request.user)
                done += 1
            except services.PaymentError as exc:
                self.message_user(request, f"Payment #{payment_id}: {exc.message}", level=messages.ERROR)
        self.message_user(
            request,
            f"{done} payment(s) {verb}.",
            level=messages.SUCCESS if done else messages.WARNING,
        )

    @admin.action(description="Release to provider now (held payments only)")
    def release_selected(self, request, queryset):
        self._run(request, queryset, services.admin_release_payment, "released")

    @admin.action(description="Refund customer in full (held payments only)")
    def refund_selected(self, request, queryset):
        self._run(request, queryset, services.admin_refund_payment, "queued for refund")


class DisputeResolveForm(forms.ModelForm):
    """Admin's resolution form: choose an outcome (+ amount for a split)."""

    resolution = forms.ChoiceField(choices=[("", "---------"), *Dispute.RESOLUTION_CHOICES])
    refund_amount = forms.DecimalField(
        max_digits=12, decimal_places=2, required=False, min_value=Decimal("0.00"),
        help_text="Only for a split: how much goes back to the customer.",
    )

    class Meta:
        model = Dispute
        fields = ("resolution", "refund_amount", "admin_note")

    def clean(self):
        cleaned = super().clean()
        resolution = cleaned.get("resolution")
        if not resolution:
            raise forms.ValidationError("Choose how to resolve this dispute.")
        if resolution == Dispute.RESOLUTION_PARTIAL and not cleaned.get("refund_amount"):
            raise forms.ValidationError("Enter the refund amount for a split resolution.")
        return cleaned


@admin.register(Dispute)
class DisputeAdmin(admin.ModelAdmin):
    list_display = ("id", "payment", "raised_by", "reason", "status", "resolution", "refund_amount", "created_at")
    list_filter = ("status", "reason", "resolution")
    search_fields = ("payment__reference", "raised_by__name", "raised_by__email", "details")
    date_hierarchy = "created_at"
    list_select_related = ("payment", "raised_by")

    _CASE_FIELDS = ("payment", "raised_by", "report", "reason", "details", "status", "created_at")
    _RESULT_FIELDS = ("resolution", "refund_amount", "admin_note", "resolved_by", "resolved_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        # Only an OPEN dispute can be acted on; resolved ones are history.
        return obj is None or obj.status == Dispute.STATUS_OPEN

    def get_form(self, request, obj=None, **kwargs):
        if obj is not None and obj.status == Dispute.STATUS_OPEN:
            kwargs["form"] = DisputeResolveForm
        return super().get_form(request, obj, **kwargs)

    def get_fields(self, request, obj=None):
        if obj is not None and obj.status == Dispute.STATUS_OPEN:
            return (*self._CASE_FIELDS, "resolution", "refund_amount", "admin_note")
        return (*self._CASE_FIELDS, *self._RESULT_FIELDS)

    def get_readonly_fields(self, request, obj=None):
        if obj is not None and obj.status == Dispute.STATUS_OPEN:
            return self._CASE_FIELDS
        return (*self._CASE_FIELDS, *self._RESULT_FIELDS)

    def save_model(self, request, obj, form, change):
        data = form.cleaned_data
        try:
            services.resolve_dispute(
                dispute_id=obj.pk,
                admin_user=request.user,
                resolution=data["resolution"],
                refund_amount=data.get("refund_amount"),
                admin_note=data.get("admin_note", ""),
            )
        except services.PaymentError as exc:
            self.message_user(request, exc.message, level=messages.ERROR)
            return
        obj.refresh_from_db()
        self.message_user(request, "Dispute resolved.", level=messages.SUCCESS)


@admin.register(Refund)
class RefundAdmin(_ReadOnlyAdmin):
    list_display = ("reference", "payment", "amount", "reason", "status", "failure_reason", "created_at")
    list_filter = ("status", "reason")
    search_fields = ("reference", "payment__reference", "gateway_refund_id")
    date_hierarchy = "created_at"
    list_select_related = ("payment",)
    actions = ("retry_failed",)

    @admin.action(description="Retry failed refunds")
    def retry_failed(self, request, queryset):
        done = 0
        for refund_id in queryset.filter(status=Refund.STATUS_FAILED).values_list("pk", flat=True):
            try:
                done += bool(services.retry_refund(refund_id=refund_id, admin_user=request.user))
            except services.PaymentError as exc:
                self.message_user(request, exc.message, level=messages.ERROR)
        self.message_user(request, f"{done} refund(s) succeeded on retry.",
                          level=messages.SUCCESS if done else messages.WARNING)


@admin.register(PaymentEvent)
class PaymentEventAdmin(_ReadOnlyAdmin):
    """Webhook log. Look here when an 'amount_mismatch_needs_review' outcome shows up."""

    list_display = ("id", "gateway", "event_id", "event_type", "payment", "outcome", "processed", "created_at")
    list_filter = ("gateway", "event_type", "processed")
    search_fields = ("event_id", "payment__reference", "outcome")
    date_hierarchy = "created_at"
