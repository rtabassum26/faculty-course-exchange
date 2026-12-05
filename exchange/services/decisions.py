"""Coordinator decisions and transactional assignment swaps."""

from django.core.exceptions import ValidationError
from django.db import transaction

from exchange.models import CourseSection, Decision, ExchangeRequest
from exchange.permissions import require_coordinator
from exchange.states import PartnerResponse, RequestStatus

from .history import record_event
from .notifications import notify_participants
from .timetable import (
    check_exchange_timetable,
    lock_faculty_timetables,
)


def _record_outcome(
    *,
    exchange,
    coordinator,
    status,
    action,
    details,
):
    """Save the outcome, history, and notifications together."""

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

    message = (
        f"Exchange #{exchange.pk} was "
        f"{exchange.get_status_display().lower()}."
    )

    if details.get("reason"):
        message += f" Reason: {details['reason'][:180]}"

    notify_participants(
        exchange=exchange,
        kind=status,
        message=message,
    )


@transaction.atomic
def decide_request(
    *,
    coordinator,
    request_id,
    action,
    reason="",
):
    """Approve only a current exchange with a valid proposed timetable."""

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

    # Rejection does not change assignments and remains available even
    # when a proposed timetable contains conflicts.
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

    # Serialize approvals involving either faculty, even when separate
    # requests exchange different sections of their timetables.
    lock_faculty_timetables(
        exchange.requester_id,
        exchange.partner_id,
    )

    # Always acquire section locks in a consistent order.
    sections = list(
        CourseSection.objects.select_for_update()
        .filter(
            pk__in=[
                exchange.requester_section_id,
                exchange.partner_section_id,
            ]
        )
        .order_by("pk")
    )

    by_id = {section.pk: section for section in sections}

    offered = by_id.get(exchange.requester_section_id)
    wanted = by_id.get(exchange.partner_section_id)

    assignment_conflict = (
        offered is None
        or wanted is None
        or offered.pk == wanted.pk
        or exchange.requester_id == exchange.partner_id
    )

    if not assignment_conflict:
        assignment_conflict = (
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

    if assignment_conflict:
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

        return exchange

    timetable = check_exchange_timetable(
        requester=exchange.requester,
        partner=exchange.partner,
        offered_section=offered,
        wanted_section=wanted,
    )

    if timetable["blocking_issues"]:
        # Raising here rolls back the transaction. No assignments,
        # approval decision, or approval notifications are written.
        raise ValidationError([
            "This exchange cannot be approved because "
            "the proposed timetables have unresolved issues.",
            *timetable["blocking_issues"],
        ])

    offered.assigned_faculty_id = exchange.partner_id
    offered.assignment_version += 1
    offered.save(
        update_fields=[
            "assigned_faculty",
            "assignment_version",
        ]
    )

    wanted.assigned_faculty_id = exchange.requester_id
    wanted.assignment_version += 1
    wanted.save(
        update_fields=[
            "assigned_faculty",
            "assignment_version",
        ]
    )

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
            "timetable_check": timetable,
        },
    )

    return exchange