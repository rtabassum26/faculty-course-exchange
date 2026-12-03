"""Create and cancel faculty exchange requests."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from exchange.models import ExchangeRequest
from exchange.permissions import require_faculty
from exchange.states import ALLOWED_TRANSITIONS, RequestStatus

from .history import record_event


@transaction.atomic
def submit_request(*, requester, original_text):
    """Preserve the exact original text and record its submission."""

    require_faculty(requester)

    if not isinstance(original_text, str) or not original_text.strip():
        raise ValidationError("Please describe your exchange request.")

    exchange = ExchangeRequest.objects.create(
        requester=requester,
        original_text=original_text,
        status=RequestStatus.SUBMITTED,
    )

    record_event(
        request=exchange,
        actor=requester,
        action="REQUEST_SUBMITTED",
        new_state=exchange.status,
    )

    return exchange


@transaction.atomic
def cancel_request(*, requester, request_id):
    """Cancel an owned, active request while holding its row lock."""

    require_faculty(requester)

    exchange = ExchangeRequest.objects.select_for_update().get(
        pk=request_id,
    )

    if exchange.requester_id != requester.pk:
        raise PermissionDenied("You can cancel only your own requests.")

    previous_state = exchange.status
    allowed_states = ALLOWED_TRANSITIONS.get(previous_state, frozenset())

    if RequestStatus.CANCELLED not in allowed_states:
        raise ValidationError(
            "This request is already closed and cannot be cancelled."
        )

    exchange.status = RequestStatus.CANCELLED
    exchange.save(update_fields=["status", "updated_at"])

    record_event(
        request=exchange,
        actor=requester,
        action="REQUEST_CANCELLED",
        previous_state=previous_state,
        new_state=exchange.status,
    )

    return exchange