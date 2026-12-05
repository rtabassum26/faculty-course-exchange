"""Coordinator decisions and transactional assignment swaps."""

from django.core.exceptions import ValidationError
from django.db import transaction

from exchange.models import CourseSection, Decision, ExchangeRequest
from exchange.permissions import require_coordinator
from exchange.states import PartnerResponse, RequestStatus

from .history import record_event
from .notifications import notify_participants


def _record_outcome(*, exchange, coordinator, status, action, details):
    """Save a terminal state and history inside the caller's transaction."""

    previous_state = exchange.status
    exchange.status = status
    exchange.save(update_fields=["status", "updated_at"])

    record_event(
        request=exchange,
        actor=coordinator,
        action=action,
        previous_state=previous_state,
        new_state=status,
        details=details,
    )
    notify_participants(
        exchange=exchange, kind=status,
        message=f"Exchange #{exchange.pk} was {exchange.get_status_display().lower()}."
                + (f" Reason: {details.get('reason', '')[:180]}"
                   if details.get("reason") else ""),
    )


@transaction.atomic
def decide_request(*, coordinator, request_id, action, reason=""):
    """Approve or reject; return the request with its committed outcome."""

    require_coordinator(coordinator)

    if action not in Decision.Action.values:
        raise ValidationError("Choose approve or reject.")

    if not isinstance(reason, str):
        raise ValidationError("The decision reason must be text.")

    reason = reason.strip()

    if action == Decision.Action.REJECT and not reason:
        raise ValidationError("A rejection reason is required.")

    exchange = ExchangeRequest.objects.select_for_update().get(
        pk=request_id,
    )

    if exchange.status != RequestStatus.PENDING_REVIEW:
        raise ValidationError("This request is not awaiting review.")

    if (
        exchange.partner_response != PartnerResponse.ACCEPTED
        or exchange.partner_responded_at is None
        or exchange.confirmed_at is None
        or exchange.partner_id is None
        or exchange.requester_section_id is None
        or exchange.partner_section_id is None
        or exchange.expected_requester_version is None
        or exchange.expected_partner_version is None
    ):
        raise ValidationError(
            "Confirmed exchange details and partner consent are required."
        )

    if action == Decision.Action.REJECT:
        Decision.objects.create(
            request=exchange,
            coordinator=coordinator,
            action=action,
            reason=reason,
        )

        _record_outcome(
            exchange=exchange,
            coordinator=coordinator,
            status=RequestStatus.REJECTED,
            action="REQUEST_REJECTED",
            details={"reason": reason},
        )

        return exchange

    # Lock section rows in the same order used during confirmation.
    sections = list(
        CourseSection.objects.select_for_update()
        .filter(pk__in=[
            exchange.requester_section_id,
            exchange.partner_section_id,
        ])
        .order_by("pk")
    )

    by_id = {section.pk: section for section in sections}

    offered = by_id.get(exchange.requester_section_id)
    wanted = by_id.get(exchange.partner_section_id)

    conflict = (
        offered is None
        or wanted is None
        or offered.pk == wanted.pk
        or exchange.requester_id == exchange.partner_id
    )

    if not conflict:
        conflict = (
            offered.assigned_faculty_id != exchange.requester_id
            or wanted.assigned_faculty_id != exchange.partner_id
            or (
                offered.assignment_version
                != exchange.expected_requester_version
            )
            or (
                wanted.assignment_version
                != exchange.expected_partner_version
            )
            or offered.semester != wanted.semester
            or wanted.course_id != exchange.desired_course_id
        )

    if conflict:
        _record_outcome(
            exchange=exchange,
            coordinator=coordinator,
            status=RequestStatus.CONFLICTED,
            action="APPROVAL_CONFLICT",
            details={
                "reason": (
                    "Current assignments no longer match "
                    "the confirmed exchange."
                ),
            },
        )

        # Return normally so the conflict state and history commit.
        return exchange

    offered.assigned_faculty_id = exchange.partner_id
    offered.assignment_version += 1
    offered.save(update_fields=[
        "assigned_faculty",
        "assignment_version",
    ])

    wanted.assigned_faculty_id = exchange.requester_id
    wanted.assignment_version += 1
    wanted.save(update_fields=[
        "assigned_faculty",
        "assignment_version",
    ])

    Decision.objects.create(
        request=exchange,
        coordinator=coordinator,
        action=action,
        reason=reason,
    )

    _record_outcome(
        exchange=exchange,
        coordinator=coordinator,
        status=RequestStatus.APPROVED,
        action="REQUEST_APPROVED",
        details={
            "requester_section": offered.section_id,
            "partner_section": wanted.section_id,
            "requester_section_version": offered.assignment_version,
            "partner_section_version": wanted.assignment_version,
        },
    )

    return exchange
