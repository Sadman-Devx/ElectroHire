from decimal import Decimal

from django.db.models import Avg
from django.utils import timezone
from rest_framework import serializers

from categories.models import Category

from .models import Provider, ProviderCategory

# Security hardening (Day 13 audit): DRF's ImageField already uses
# Pillow to confirm an uploaded file's *content* really is a decodable
# image (rejecting a renamed .php/.exe, for instance) — but neither
# Django nor DRF caps how *large* that image is allowed to be. Without
# this, a single "valid" 500MB image would still sail through,
# filling up disk (MEDIA_ROOT) or spiking memory during Pillow's own
# decode step. 5MB comfortably fits any real profile photo.
MAX_PHOTO_SIZE_BYTES = 5 * 1024 * 1024

# Sanity bounds for advertised prices (BDT) -- same ceiling bookings use
# for a quote, so a typo like an extra five zeros is rejected early.
MAX_ADVERTISED_PRICE = Decimal("1000000")
PRICING_FIELDS = ("visit_fee", "hourly_rate", "starting_price")


def _price_field(**kwargs):
    return serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=MAX_ADVERTISED_PRICE,
        required=False,
        **kwargs,
    )


class ProviderProfileSetupSerializer(serializers.Serializer):
    """
    Backs POST /api/providers/profile/ (Dev 2, Day 4)

    Request (per API Contract):
        {"categories": [1, 2], "area": "...", "experience": 8,
         "description": "...", "photo": <file>}

    Auth required (JWT). Creates or updates the *caller's own*
    Provider row (one-to-one with the authenticated user) and resets
    status back to "pending" on every write — a provider editing an
    already-approved profile should go through admin review again,
    same as a first-time submission.
    """

    categories = serializers.ListField(
        child=serializers.IntegerField(), allow_empty=False
    )
    area = serializers.CharField(max_length=100)
    experience = serializers.IntegerField(min_value=0)
    description = serializers.CharField(allow_blank=True, required=False, default="")
    photo = serializers.ImageField(required=False, allow_null=True)

    # Hybrid pricing. All optional so older clients that don't send them
    # keep working; a field that is *omitted* on an edit is left untouched,
    # a field sent as empty clears hourly_rate / starting_price (visit_fee
    # cleared == free visit, 0.00).
    visit_fee = _price_field(allow_null=True)
    hourly_rate = _price_field(allow_null=True)
    starting_price = _price_field(allow_null=True)

    def validate_categories(self, value):
        existing_ids = set(
            Category.objects.filter(id__in=value).values_list("id", flat=True)
        )
        missing = [cid for cid in value if cid not in existing_ids]
        if missing:
            raise serializers.ValidationError(f"Invalid category id(s): {missing}")
        return value

    def validate_photo(self, value):
        if value and value.size > MAX_PHOTO_SIZE_BYTES:
            raise serializers.ValidationError(
                f"Photo must be {MAX_PHOTO_SIZE_BYTES // (1024 * 1024)}MB or smaller."
            )
        return value

    def save(self, **kwargs):
        user = self.context["request"].user
        validated = self.validated_data

        defaults = {
            "area": validated["area"],
            "experience": validated["experience"],
            "description": validated.get("description", ""),
            # Every write (create or edit) goes back to pending
            # for re-review — see docstring above.
            "status": "pending",
        }
        # Pricing: only touch what the client actually sent.
        for field in PRICING_FIELDS:
            if field in validated:
                value = validated[field]
                if field == "visit_fee" and value is None:
                    value = Decimal("0.00")  # visit_fee is NOT NULL: empty == free visit
                defaults[field] = value

        provider, _ = Provider.objects.update_or_create(user=user, defaults=defaults)

        photo = validated.get("photo")
        if photo is not None:
            provider.photo = photo
            provider.save(update_fields=["photo"])

        # Replace category links with exactly what was submitted this time.
        ProviderCategory.objects.filter(provider=provider).delete()
        ProviderCategory.objects.bulk_create(
            [
                ProviderCategory(provider=provider, category_id=cid)
                for cid in validated["categories"]
            ]
        )

        return provider


class ProviderDetailSerializer(serializers.ModelSerializer):
    """
    Backs GET /api/providers/{id}/ (Dev 2, Day 4) — public, no auth.

    member_since is exposed as a plain "YYYY-MM-DD" string even though
    Provider.created_at is a DateTimeField column. DRF will NOT
    auto-coerce a DateTimeField into a DateField serializer field, so
    this uses a SerializerMethodField with an explicit
    django.utils.timezone conversion — the same fix pattern already
    used for the equivalent member_since bug elsewhere in the project.

    avg_rating / review_count now come from a live aggregate over the
    Rating model (Day 7, Dev 2) instead of the earlier hardcoded 0 / 0.0
    placeholders — field names were already contract-correct, so this is
    the only change needed here.

    user_id is an addition beyond the API Contract PDF (which only
    lists id/name/area/experience/description/photo/categories/
    avg_rating/review_count/member_since for this endpoint). Added so
    the frontend can link "message sent" straight into
    /chats?with=<user_id> — the Chat API is keyed by provider_id for
    sending (see contacts/urls.py), but the conversation list and
    ChatsPage route are keyed by the *other user's* id, which nothing
    on the provider detail response otherwise exposes. Read-only,
    additive, safe against the existing contract.
    """

    name = serializers.CharField(source="user.name", read_only=True)
    user_id = serializers.IntegerField(source="user.id", read_only=True)
    categories = serializers.SerializerMethodField()
    avg_rating = serializers.SerializerMethodField()
    review_count = serializers.SerializerMethodField()
    member_since = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()

    class Meta:
        model = Provider
        fields = [
            "id",
            "user_id",
            "name",
            "area",
            "experience",
            "description",
            "photo",
            "categories",
            "avg_rating",
            "review_count",
            "member_since",
            "visit_fee",
            "hourly_rate",
            "starting_price",
        ]

    def get_categories(self, obj):
        return list(obj.categories.values_list("name", flat=True))

    def get_photo(self, obj):
        if not obj.photo:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.photo.url) if request else obj.photo.url

    def get_avg_rating(self, obj):
        avg = obj.ratings.aggregate(avg=Avg("rating_value"))["avg"]
        return round(avg, 1) if avg is not None else 0.0

    def get_review_count(self, obj):
        return obj.ratings.count()

    def get_member_since(self, obj):
        local_dt = timezone.localtime(obj.created_at)
        return local_dt.date().isoformat()


# ── Dev 1, Day 4 ─────────────────────────────────────────────────────
class ProviderListSerializer(serializers.ModelSerializer):
    """
    Backs GET /api/providers/ (Dev 1, Day 4) — public, no auth.

    Shape matches the API Contract exactly:
        {"id", "name", "area", "experience", "photo", "categories",
         "avg_rating", "review_count", "status"}

    avg_rating / review_count are annotated onto the queryset in
    ProviderListView.get_queryset (Day 7, Dev 2) rather than recomputed
    per-row here, so this just reads the annotated attributes straight
    off each Provider instance — cheaper than N+1 aggregate queries.
    """

    name = serializers.CharField(source="user.name", read_only=True)
    categories = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()
    avg_rating = serializers.SerializerMethodField()
    review_count = serializers.SerializerMethodField()

    class Meta:
        model = Provider
        fields = [
            "id",
            "name",
            "area",
            "experience",
            "photo",
            "categories",
            "avg_rating",
            "review_count",
            "status",
            "visit_fee",
            "hourly_rate",
            "starting_price",
        ]

    def get_categories(self, obj):
        return list(obj.categories.values_list("name", flat=True))

    def get_photo(self, obj):
        if not obj.photo:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.photo.url) if request else obj.photo.url

    def get_avg_rating(self, obj):
        # Populated via .annotate(_avg_rating=Avg(...)) in
        # ProviderListView.get_queryset; falls back to 0.0 for any
        # provider with no ratings (Avg() returns None there, and for
        # safety if this serializer is ever used without the annotation).
        avg = getattr(obj, "_avg_rating", None)
        return round(avg, 1) if avg is not None else 0.0

    def get_review_count(self, obj):
        return getattr(obj, "_review_count", 0) or 0


# ── Dev 3, Day 9 ─────────────────────────────────────────────────────
class ProviderMeSerializer(serializers.ModelSerializer):
    """
    Backs GET /api/providers/me/ (Dev 3, Day 9) — auth required.

    Not in the API Contract PDF. Added to unblock the Provider Profile
    Edit Page, which needs to pre-fill its form with the *caller's own*
    current values, and to show a Verified/Active badge with real data
    instead of guessing.

    Differs from ProviderDetailSerializer (public, read-only display)
    in two ways that only matter for an edit form:
      - categories is a list of {"id", "name"} objects, not bare
        names — CategoryMultiSelect needs ids to pre-check the right
        chips, a name alone can't round-trip back into a selection.
      - status and verified are exposed here specifically because
        ProviderDashboardPage's Day 6 comment flagged both as missing
        ("the backend has no endpoint today that tells a provider
        their own status") — this endpoint finally closes that gap.
    """

    categories = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()
    verified = serializers.BooleanField(source="user.verified", read_only=True)

    class Meta:
        model = Provider
        fields = [
            "id",
            "area",
            "experience",
            "description",
            "photo",
            "status",
            "categories",
            "verified",
            "visit_fee",
            "hourly_rate",
            "starting_price",
        ]

    def get_categories(self, obj):
        return [
            {"id": category.id, "name": category.name}
            for category in obj.categories.all()
        ]

    def get_photo(self, obj):
        if not obj.photo:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.photo.url) if request else obj.photo.url