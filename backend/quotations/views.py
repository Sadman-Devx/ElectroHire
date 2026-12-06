from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from bookings.models import Booking
from core.response import error_response, first_error_message, success_response
from users.models import User

from . import services
from .models import Quotation
from .serializers import (
    QuotationCreateSerializer,
    QuotationRejectSerializer,
    QuotationSerializer,
)

_OUTCOME_MESSAGES = {
    "visit_fee_only": "Quotation rejected. Only the agreed visit fee will be charged.",
    "cancelled": "Quotation rejected. The visit was free, so nothing is owed and the booking is cancelled.",
    "kept_previous": "Revision rejected. Your earlier approved quotation stays in force.",
}


def _serialize(quotation, request, audience):
    quotation = Quotation.objects.prefetch_related("materials").get(pk=quotation.pk)
    return QuotationSerializer(
        quotation, context={"request": request, "audience": audience}
    ).data


def _service_error(exc):
    return error_response(exc.message, status_code=exc.status_code)


class QuotationCreateView(APIView):
    """
    POST /api/quotations/   (provider only)

    Sends (or revises) the itemised quotation for a booking the provider
    has confirmed. See quotations/services.py for every rule; the 20%
    re-approval rule is applied there. Accepts JSON or multipart (for
    material receipt photos) -- see QuotationCreateSerializer.
    """

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request):
        if request.user.role != User.ROLE_PROVIDER or getattr(
            request.user, "provider_profile", None
        ) is None:
            return error_response(
                "Only providers can send quotations.", status_code=status.HTTP_403_FORBIDDEN
            )

        serializer = QuotationCreateSerializer.from_request(request)
        if not serializer.is_valid():
            return error_response(
                first_error_message(serializer.errors),
                status_code=status.HTTP_400_BAD_REQUEST,
                errors=serializer.errors,
            )
        validated = serializer.validated_data

        try:
            quotation = services.send_quotation(
                booking_id=validated["booking_id"],
                provider_user=request.user,
                labor_charge=validated["labor_charge"],
                materials=[dict(item) for item in validated.get("materials", [])],
                note=validated.get("note", ""),
            )
        except services.QuotationError as exc:
            return _service_error(exc)

        message = (
            "Revision is within the approved budget and was applied automatically."
            if quotation.auto_approved
            else "Revision needs the customer's approval again (more than "
            f"{services.get_reapproval_threshold():g}% above the approved price)."
            if quotation.requires_reapproval
            else "Quotation sent to the customer."
        )
        return success_response(
            message=message,
            data=_serialize(quotation, request, "provider"),
            status_code=status.HTTP_201_CREATED,
        )


class BookingQuotationListView(APIView):
    """
    GET /api/quotations/booking/{booking_id}/

    Every version of the booking's quotation, newest first. Visible to the
    booking's customer and its provider only (anyone else gets a 404).
    The provider's copy includes commission/net fields; the customer's
    never does.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, booking_id):
        booking = (
            Booking.objects.select_related("provider")
            .filter(pk=booking_id)
            .first()
        )
        if booking is None:
            return error_response("Booking not found.", status_code=status.HTTP_404_NOT_FOUND)

        is_provider = booking.provider.user_id == request.user.id
        is_customer = booking.user_id == request.user.id
        if not (is_provider or is_customer):
            return error_response("Booking not found.", status_code=status.HTTP_404_NOT_FOUND)

        quotations = Quotation.objects.filter(booking=booking).prefetch_related("materials")
        data = QuotationSerializer(
            quotations,
            many=True,
            context={"request": request, "audience": "provider" if is_provider else "customer"},
        ).data
        return success_response(data=data, count=len(data))


class QuotationAcceptView(APIView):
    """POST /api/quotations/{id}/accept/  (the booking's customer)"""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            quotation = services.accept_quotation(quotation_id=pk, customer_user=request.user)
        except services.QuotationError as exc:
            return _service_error(exc)
        return success_response(
            message="Quotation accepted. You can now pay online or pay the provider in cash.",
            data=_serialize(quotation, request, "customer"),
        )


class QuotationRejectView(APIView):
    """
    POST /api/quotations/{id}/reject/  (the booking's customer)

    Body (optional): {"reason": "Too expensive"}
    Rejecting the FIRST quotation means only the agreed visit/diagnosis
    fee is charged; rejecting a later revision keeps the earlier approval.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        body = QuotationRejectSerializer(data=request.data)
        if not body.is_valid():
            return error_response(
                first_error_message(body.errors),
                status_code=status.HTTP_400_BAD_REQUEST,
                errors=body.errors,
            )
        try:
            quotation, outcome = services.reject_quotation(
                quotation_id=pk,
                customer_user=request.user,
                reason=body.validated_data.get("reason", ""),
            )
        except services.QuotationError as exc:
            return _service_error(exc)

        data = _serialize(quotation, request, "customer")
        data["outcome"] = outcome
        return success_response(message=_OUTCOME_MESSAGES[outcome], data=data)


class QuotationWithdrawView(APIView):
    """POST /api/quotations/{id}/withdraw/  (the booking's provider)"""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            quotation = services.withdraw_quotation(quotation_id=pk, provider_user=request.user)
        except services.QuotationError as exc:
            return _service_error(exc)
        return success_response(
            message="Quotation withdrawn.", data=_serialize(quotation, request, "provider")
        )
