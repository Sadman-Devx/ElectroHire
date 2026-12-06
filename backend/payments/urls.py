from django.urls import path

from .views import (
    BookingPaymentView,
    MyPaymentsView,
    PaymentCancelView,
    PaymentConfirmView,
    PaymentCreateView,
    PaymentDisputeView,
    PaymentWebhookView,
    ProviderPaymentsView,
    SandboxPayView,
)

app_name = "payments"

urlpatterns = [
    path("", PaymentCreateView.as_view(), name="create"),
    # Literal paths first, same habit as bookings/urls.py.
    path("mine/", MyPaymentsView.as_view(), name="mine"),
    path("provider/", ProviderPaymentsView.as_view(), name="provider"),
    path("booking/<int:booking_id>/", BookingPaymentView.as_view(), name="booking"),
    path("webhooks/<str:gateway>/", PaymentWebhookView.as_view(), name="webhook"),
    path("<int:pk>/confirm/", PaymentConfirmView.as_view(), name="confirm"),
    path("<int:pk>/dispute/", PaymentDisputeView.as_view(), name="dispute"),
    path("<int:pk>/cancel/", PaymentCancelView.as_view(), name="cancel"),
    path("<int:pk>/sandbox-pay/", SandboxPayView.as_view(), name="sandbox-pay"),
]
