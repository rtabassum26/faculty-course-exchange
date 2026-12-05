"""Record the selected partner's response to an exchange."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from exchange.models import ExchangeRequest
from exchange.permissions import require_faculty
from exchange.states import PartnerResponse, RequestStatus

from .history import record_event
from .notifications import notify_participants


@transaction.atomic
def respond_to_request(*, partner, request_id, response):
    """Accept or decline an exchange addressed to this faculty member."""

    require_faculty(partner)

    if response not in {
        PartnerResponse.ACCEPTED,
        PartnerResponse.DECLINED,
    }:
        raise ValidationError("Choose accept or decline.")

    exchange = ExchangeRequest.objects.select_for_update().get(
        pk=request_id,
    )

    if exchange.partner_id != partner.pk:
        raise PermissionDenied(
            "Only the selected partner can respond to this request."
        )

    if exchange.status != RequestStatus.AWAITING_PARTNER:
        raise ValidationError(
            "This request is no longer awaiting a partner response."
        )

    previous_state = exchange.status

    exchange.partner_response = response
    exchange.partner_responded_at = timezone.now()

    if response == PartnerResponse.ACCEPTED:
        exchange.status = RequestStatus.PENDING_REVIEW
        action = "PARTNER_ACCEPTED"
    else:
        exchange.status = RequestStatus.DECLINED
        action = "PARTNER_DECLINED"

    exchange.save(update_fields=[
        "partner_response",
        "partner_responded_at",
        "status",
        "updated_at",
    ])

    record_event(
        request=exchange,
        actor=partner,
        action=action,
        previous_state=previous_state,
        new_state=exchange.status,
        details={"response": response},
    )

    notify_participants(
        exchange=exchange, kind=action,
        message=f"Exchange #{exchange.pk}: your partner {response.lower()} the request.",
        recipients={exchange.requester_id},
    )
    return exchange
