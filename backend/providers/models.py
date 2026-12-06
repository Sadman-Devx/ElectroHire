from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from categories.models import Category


class Provider(models.Model):
    """Provider Model — user(FK), area, experience, description, photo, status."""

    STATUS_CHOICES = (
        ("pending", "Pending"),
        ("active", "Active"),
        ("rejected", "Rejected"),
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="provider_profile"
    )
    categories = models.ManyToManyField(
        Category, through="ProviderCategory", related_name="providers", blank=True
    )
    area = models.CharField(max_length=100, blank=True)
    experience = models.PositiveIntegerField(default=0, help_text="Years of experience")
    description = models.TextField(blank=True)
    photo = models.ImageField(upload_to="provider_photos/", blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")

    # --- Hybrid pricing (Quotation system) -------------------------------
    # All three are what the provider *advertises* in the public directory.
    #   visit_fee       charged for coming out / diagnosing. It is snapshotted
    #                   onto Booking.agreed_visit_fee when a customer books,
    #                   so later profile edits never change an agreed fee.
    #                   0.00 means "free visit".
    #   hourly_rate     indicative labour rate (null = not advertised).
    #   starting_price  "jobs start from" price (null = not advertised).
    # The binding price of a job is always the customer-approved quotation
    # (see the `quotations` app), never these advertised numbers.
    visit_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("1000000"))],
        help_text="Visit / diagnosis fee in BDT. 0 = free visit.",
    )
    hourly_rate = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("1000000"))],
        help_text="Indicative hourly labour rate in BDT.",
    )
    starting_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("1000000"))],
        help_text="'Starting from' price in BDT.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.name} ({self.status})"


class ProviderCategory(models.Model):
    """Explicit Junction Table — Provider <-> Category (many-to-many)."""

    provider = models.ForeignKey(Provider, on_delete=models.CASCADE)
    category = models.ForeignKey(Category, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("provider", "category")
        verbose_name_plural = "Provider Categories"

    def __str__(self):
        return f"{self.provider} -> {self.category}"   