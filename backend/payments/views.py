import logging

from django.core.exceptions import ImproperlyConfigured
from django.conf import settings
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.views import APIView

from bookings.models import Booking
from core.response import error_response, first_error_message, success_response

from . import config, services
from .gateways import WebhookVerificationError, get_gateway
from .models import Payment
from .serializers import (
    DisputeCreateSerializer,
    PaymentCreateSerializer,
    PaymentSerializer,
    SandboxOutcomeSerializer,
)

logger = logging.getLogger(__name__)


def _queryset():
    return Payment.objects.select_related("booking").prefetch_related("disputes")


def _serialize(payment, request, audience="customer", many=False):
    return PaymentSerializer(
        payment, many=many, context={"request": request, "audience": audience}
    ).data


def _payment_error(exc):
    return error_response(exc.message, status_code=exc.status_code)


def _bad_input(serializer):
    return error_response(
        first_error_message(serializer.errors),
        status_code=status.HTTP_400_BAD_REQUEST,
        errors=serializer.errors,
    )


def _gateway_unavailable():
    return error_response(
        "Online payments are temporarily unavailable.",
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


class PaymentCreateView(APIView):
    """
    POST /api/payments/   body: {"booking_id": 7}

    Starts (or returns the still-open) online payment for the caller's
    own booking. The amount comes from the server, never the client.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        body = PaymentCreateSerializer(data=request.data)
        if not body.is_valid():
            return _bad_input(body)
        try:
            payment = services.initiate_payment(
                booking_id=body.validated_data["booking_id"], customer=request.user
            )
        except services.PaymentError as exc:
            return _payment_error(exc)
        except ImproperlyConfigured:
            logger.exception("Payment gateway is misconfigured")
            return _gateway_unavailable()
        payment = _queryset().get(pk=payment.pk)
        return success_response(
            message="Payment started.",
            data=_serialize(payment, request),
            status_code=status.HTTP_201_CREATED,
        )


class BookingPaymentView(APIView):
    """
    GET /api/payments/booking/{booking_id}/

    The booking's current payment (most recent), or no `data` when there
    is none. Visible to the booking's customer and provider only.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, booking_id):
        booking = Booking.objects.select_related("provider").filter(pk=booking_id).first()
        if booking is None:
            return error_response("Booking not found.", status_code=status.HTTP_404_NOT_FOUND)
        is_provider = booking.provider.user_id == request.user.id
        if not (is_provider or booking.user_id == request.user.id):
            return error_response("Booking not found.", status_code=status.HTTP_404_NOT_FOUND)

        payment = _queryset().filter(booking=booking).order_by("-id").first()
        if payment is None:
            return success_response()
        return success_response(
            data=_serialize(payment, request, "provider" if is_provider else "customer")
        )


class PaymentConfirmView(APIView):
    """POST /api/payments/{id}/confirm/  (customer: service done -> release)"""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            payment = services.customer_confirm_payment(payment_id=pk, customer=request.user)
        except services.PaymentError as exc:
            return _payment_error(exc)
        return success_response(
            message="Thanks! The provider has been paid.",
            data=_serialize(_queryset().get(pk=payment.pk), request),
        )


class PaymentDisputeView(APIView):
    """POST /api/payments/{id}/dispute/  body: {"reason": "...", "details": "..."}"""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        body = DisputeCreateSerializer(data=request.data)
        if not body.is_valid():
            return _bad_input(body)
        try:
            services.raise_dispute(
                payment_id=pk,
                customer=request.user,
                reason=body.validated_data["reason"],
                details=body.validated_data.get("details", ""),
            )
        except services.PaymentError as exc:
            return _payment_error(exc)
        return success_response(
            message="Dispute opened. The payment is on hold until our team resolves it.",
            data=_serialize(_queryset().get(pk=pk), request),
            status_code=status.HTTP_201_CREATED,
        )


class PaymentCancelView(APIView):
    """POST /api/payments/{id}/cancel/  (customer abandons an unpaid checkout)"""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            payment = services.cancel_payment(payment_id=pk, customer=request.user)
        except services.PaymentError as exc:
            return _payment_error(exc)
        return success_response(
            message="Payment cancelled.",
            data=_serialize(_queryset().get(pk=payment.pk), request),
        )


class MyPaymentsView(APIView):
    """GET /api/payments/mine/ -- the caller's payments as a customer."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        payments = _queryset().filter(customer=request.user)[:100]
        data = _serialize(payments, request, many=True)
        return success_response(data=data, count=len(data))


class ProviderPaymentsView(APIView):
    """GET /api/payments/provider/ -- escrow overview for the signed-in provider."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        provider = getattr(request.user, "provider_profile", None)
        if provider is None:
            return error_response(
                "You do not have a provider profile", status_code=status.HTTP_404_NOT_FOUND
            )
        payments = _queryset().filter(provider=provider)[:100]
        data = _serialize(payments, request, "provider", many=True)
        held = sum(
            (p.provider_amount for p in payments if p.status in Payment.ESCROW_STATUSES),
            start=0,
        )
        return success_response(data=data, count=len(data), held_for_you=f"{held:.2f}")


class SandboxPayView(APIView):
    """
    POST /api/payments/{id}/sandbox-pay/   body: {"outcome": "success"|"failure"}

    DEV/STAGING ONLY. Lets the owner of a sandbox payment fire a correctly
    signed fake gateway event through the real webhook path, so the whole
    flow can be tried without a gateway account. 404 unless the sandbox
    gateway is allowed (DEBUG, or PAYMENT_ALLOW_SANDBOX).
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not config.sandbox_allowed():
            return error_response("Not found.", status_code=status.HTTP_404_NOT_FOUND)
        body = SandboxOutcomeSerializer(data=request.data)
        if not body.is_valid():
            return _bad_input(body)

        payment = Payment.objects.filter(pk=pk, customer=request.user).first()
        if payment is None:
            return error_response("Payment not found.", status_code=status.HTTP_404_NOT_FOUND)
        try:
            outcome = services.simulate_sandbox_event(payment, body.validated_data["outcome"])
        except services.PaymentError as exc:
            return _payment_error(exc)
        return success_response(
            message=f"Sandbox gateway event processed: {outcome}.",
            data=_serialize(_queryset().get(pk=pk), request),
        )


class PaymentWebhookView(APIView):
    """
    POST /api/payments/webhooks/{gateway}/

    Called by the payment gateway, not by a browser: no JWT, no throttle
    (the HMAC signature is the authentication). The RAW body is verified
    before anything is parsed, and every event is processed idempotently.

        200  event verified (also for duplicates / unknown payments)
        400  signature missing/invalid/stale
        404  not the configured gateway
        503  webhook secret not configured
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    def post(self, request, gateway):
        if gateway.lower() != config.get_gateway_name():
            return error_response("Not found.", status_code=status.HTTP_404_NOT_FOUND)
        try:
            gateway_impl = get_gateway(gateway)
            raw_body = request.body  # read the raw bytes BEFORE any parsing
            event = gateway_impl.verify_webhook(request.headers, raw_body)
        except WebhookVerificationError as exc:
            logger.warning("Rejected %s webhook: %s", gateway, exc)
            return error_response("Invalid webhook.", status_code=status.HTTP_400_BAD_REQUEST)
        except ImproperlyConfigured:
            logger.exception("Webhook received but the gateway is not configured")
            return _gateway_unavailable()

        outcome = services.process_gateway_event(gateway_impl.name, event)
        return success_response(message=outcome)
