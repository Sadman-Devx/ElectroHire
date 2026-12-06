import json
from decimal import Decimal

from rest_framework import serializers

from bookings.commission import money_str
from core.response import first_error_message  # noqa: F401  (re-export for views)

from .models import Quotation, QuotationMaterial

MAX_RECEIPT_SIZE_BYTES = 5 * 1024 * 1024
MAX_AMOUNT = Decimal("1000000")


# ── Input ────────────────────────────────────────────────────────────────


class MaterialInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    cost = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0"), max_value=MAX_AMOUNT
    )
    vendor = serializers.CharField(max_length=120, allow_blank=True, required=False, default="")
    receipt_number = serializers.CharField(
        max_length=60, allow_blank=True, required=False, default=""
    )
    receipt_image = serializers.ImageField(required=False, allow_null=True)

    def validate_receipt_image(self, value):
        if value and value.size > MAX_RECEIPT_SIZE_BYTES:
            raise serializers.ValidationError(
                f"Receipt photo must be {MAX_RECEIPT_SIZE_BYTES // (1024 * 1024)}MB or smaller."
            )
        return value


class QuotationCreateSerializer(serializers.Serializer):
    """
    POST /api/quotations/ body.

    JSON:        {"booking_id": 7, "labor_charge": "800", "note": "...",
                  "materials": [{"name": "MCB 32A", "cost": "450",
                                 "vendor": "Hasan Electric", "receipt_number": "R-1002"}]}
    multipart:   same fields, `materials` as a JSON string, and optional
                 receipt photos as files named receipt_0, receipt_1, ...
                 (index = position in `materials`).

    There is deliberately NO visit_fee input: the visit fee is the one
    the customer agreed when booking (Booking.agreed_visit_fee).
    """

    booking_id = serializers.IntegerField()
    labor_charge = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0"), max_value=MAX_AMOUNT
    )
    note = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    materials = MaterialInputSerializer(many=True, required=False, default=list)

    @classmethod
    def from_request(cls, request):
        """Build the serializer from JSON *or* multipart request data."""
        data = {
            "booking_id": request.data.get("booking_id"),
            "labor_charge": request.data.get("labor_charge"),
            "note": request.data.get("note", ""),
        }
        raw_materials = request.data.get("materials", [])
        if isinstance(raw_materials, str):
            try:
                raw_materials = json.loads(raw_materials or "[]")
            except ValueError:
                raw_materials = None
        if not isinstance(raw_materials, list) or not all(
            isinstance(item, dict) for item in raw_materials
        ):
            instance = cls(data={"booking_id": data["booking_id"]})
            instance._materials_malformed = True
            return instance

        materials = []
        for index, item in enumerate(raw_materials):
            item = dict(item)
            upload = request.FILES.get(f"receipt_{index}")
            if upload is not None:
                item["receipt_image"] = upload
            else:
                item.pop("receipt_image", None)  # never trust a JSON-supplied path
            materials.append(item)
        data["materials"] = materials
        return cls(data=data)

    def is_valid(self, *args, **kwargs):
        if getattr(self, "_materials_malformed", False):
            self._errors = {"materials": ["Materials must be a list of items."]}
            return False
        return super().is_valid(*args, **kwargs)

    def validate_materials(self, value):
        if len(value) > 20:
            raise serializers.ValidationError("A quotation can list at most 20 materials.")
        return value


class QuotationRejectSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255, allow_blank=True, required=False, default="")


# ── Output ───────────────────────────────────────────────────────────────


class QuotationMaterialSerializer(serializers.ModelSerializer):
    receipt_image = serializers.SerializerMethodField()
    has_receipt = serializers.SerializerMethodField()

    class Meta:
        model = QuotationMaterial
        fields = ["id", "name", "cost", "vendor", "receipt_number", "receipt_image", "has_receipt"]

    def get_receipt_image(self, obj):
        if not obj.receipt_image:
            return None
        request = self.context.get("request")
        url = obj.receipt_image.url
        return request.build_absolute_uri(url) if request else url

    def get_has_receipt(self, obj):
        return bool(obj.receipt_image or obj.receipt_number)


class QuotationSerializer(serializers.ModelSerializer):
    """
    One quotation. `line_items` carries the three separate lines (visit
    fee / labor / materials) in display order, with materials expanded
    underneath their line.

    Commission fields are only included for the PROVIDER's view
    (context["audience"] == "provider"); a customer never sees them --
    same rule as the rest of the booking API.
    """

    materials = QuotationMaterialSerializer(many=True, read_only=True)
    line_items = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    previous_approved_total = serializers.SerializerMethodField()

    class Meta:
        model = Quotation
        fields = [
            "id",
            "booking_id",
            "version",
            "status",
            "status_label",
            "visit_fee",
            "labor_charge",
            "materials_cost",
            "total_amount",
            "line_items",
            "materials",
            "note",
            "response_note",
            "requires_reapproval",
            "auto_approved",
            "increase_percent",
            "previous_approved_total",
            "created_at",
            "responded_at",
        ]

    def get_line_items(self, obj):
        return [
            {"key": "visit_fee", "label": "Visit / diagnosis fee", "amount": money_str(obj.visit_fee)},
            {"key": "labor", "label": "Labor charge", "amount": money_str(obj.labor_charge)},
            {
                "key": "materials",
                "label": "Materials",
                "amount": money_str(obj.materials_cost),
                "items": QuotationMaterialSerializer(
                    obj.materials.all(), many=True, context=self.context
                ).data,
            },
        ]

    def get_previous_approved_total(self, obj):
        # Only meaningful for a revision awaiting re-approval: what the
        # customer already approved, so the UI can show the jump.
        if obj.requires_reapproval and obj.baseline_total is not None:
            return money_str(obj.baseline_total)
        return None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if self.context.get("audience") == "provider":
            data["commission_rate"] = money_str(instance.commission_rate)
            data["commissionable_amount"] = money_str(instance.commissionable_amount)
            data["commission_amount"] = money_str(instance.commission_amount)
            data["provider_net_amount"] = money_str(
                instance.total_amount - instance.commission_amount
            )
        return data
