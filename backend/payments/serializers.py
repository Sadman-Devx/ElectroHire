from rest_framework import serializers

from bookings.commission import money_str

from .models import Dispute, Payment


class DisputeCreateSerializer(serializers.Serializer):
    reason = serializers.ChoiceField(choices=Dispute.REASON_CHOICES)
    details = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class PaymentCreateSerializer(serializers.Serializer):
    booking_id = serializers.IntegerField()


class SandboxOutcomeSerializer(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=["success", "failure"])


class PaymentSerializer(serializers.ModelSerializer):
    """
    Escrow view of one payment.

    audience "customer": amounts + what the customer can do next. Never
    commission (same rule as the booking API).
    audience "provider": adds commission and the provider's payable amount,
    and what they're waiting for.
    """

    status_label = serializers.CharField(source="get_status_display", read_only=True)
    booking_id = serializers.IntegerField(read_only=True)
    is_sandbox = serializers.SerializerMethodField()
    can_confirm = serializers.SerializerMethodField()
    can_dispute = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    open_dispute = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = [
            "id",
            "reference",
            "booking_id",
            "status",
            "status_label",
            "amount",
            "currency",
            "refunded_amount",
            "checkout_url",
            "is_sandbox",
            "held_at",
            "auto_release_at",
            "customer_confirmed_at",
            "released_at",
            "release_reason",
            "can_confirm",
            "can_dispute",
            "can_cancel",
            "open_dispute",
            "created_at",
        ]

    def get_is_sandbox(self, obj):
        return obj.gateway == "sandbox"

    def get_can_confirm(self, obj):
        return (
            obj.status == Payment.STATUS_HELD
            and obj.booking.status == "completed"
        )

    def get_can_dispute(self, obj):
        return obj.status == Payment.STATUS_HELD

    def get_can_cancel(self, obj):
        return obj.status == Payment.STATUS_INITIATED

    def get_open_dispute(self, obj):
        dispute = next((d for d in obj.disputes.all() if d.status == Dispute.STATUS_OPEN), None)
        if dispute is None:
            return None
        return {
            "id": dispute.id,
            "reason": dispute.reason,
            "reason_label": dispute.get_reason_display(),
            "created_at": dispute.created_at,
        }

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if self.context.get("audience") == "provider":
            data["commission_amount"] = money_str(instance.commission_amount)
            data["provider_amount"] = money_str(instance.provider_amount)
            # Providers can't confirm or dispute a customer's payment.
            data["can_confirm"] = data["can_dispute"] = data["can_cancel"] = False
            data.pop("checkout_url", None)
        return data
