from django.urls import path

from .views import (
    BookingQuotationListView,
    QuotationAcceptView,
    QuotationCreateView,
    QuotationRejectView,
    QuotationWithdrawView,
)

app_name = "quotations"

urlpatterns = [
    path("", QuotationCreateView.as_view(), name="create"),
    # Literal prefix before the "<int:pk>/..." routes, same ordering
    # habit as bookings/urls.py and providers/urls.py.
    path("booking/<int:booking_id>/", BookingQuotationListView.as_view(), name="booking-list"),
    path("<int:pk>/accept/", QuotationAcceptView.as_view(), name="accept"),
    path("<int:pk>/reject/", QuotationRejectView.as_view(), name="reject"),
    path("<int:pk>/withdraw/", QuotationWithdrawView.as_view(), name="withdraw"),
]
