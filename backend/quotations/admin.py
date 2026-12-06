from django.contrib import admin

from .models import Quotation, QuotationMaterial


class QuotationMaterialInline(admin.TabularInline):
    model = QuotationMaterial
    extra = 0
    can_delete = False
    fields = ("name", "cost", "vendor", "receipt_number", "receipt_image")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Quotation)
class QuotationAdmin(admin.ModelAdmin):
    """
    Read-only monitor. A quotation is a record of what two people agreed;
    staff never edit it (that would silently change a customer's price) --
    disputes about it go through the payments dispute flow.
    """

    list_display = (
        "id",
        "booking",
        "version",
        "status",
        "visit_fee",
        "labor_charge",
        "materials_cost",
        "total_amount",
        "commission_amount",
        "requires_reapproval",
        "auto_approved",
        "created_at",
    )
    list_filter = ("status", "requires_reapproval", "auto_approved")
    search_fields = ("booking__user__name", "booking__provider__user__name", "booking__id")
    inlines = [QuotationMaterialInline]
    date_hierarchy = "created_at"
    list_select_related = ("booking",)

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
