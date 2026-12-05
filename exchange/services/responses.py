"""Record partner responses after checking current exchange conditions."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from exchange.models import CourseSection, ExchangeRequest
from exchange.permissions import require_faculty
from exchange.states import PartnerResponse, RequestStatus

from .history import record_event
from .notifications import notify_participants
from .timetable import (
    check_exchange_timetable,
    lock_faculty_timetables,
)


@transaction.atomic
def respond_to_request(*, partner, request_id, response):
    """Accept a valid exchange or decline an awaiting request."""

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

    response_details = {"response": response}

    if response == PartnerResponse.ACCEPTED:
        if (
            exchange.confirmed_at is None
            or exchange.requester_section_id is None
            or exchange.partner_section_id is None
            or exchange.expected_requester_version is None
            or exchange.expected_partner_version is None
            or exchange.desired_course_id is None
        ):
            raise ValidationError(
                "The exchange details are incomplete. "
                "This request cannot be accepted."
            )

        lock_faculty_timetables(
            exchange.requester_id,
            exchange.partner_id,
        )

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
                or offered.course_id == wanted.course_id
            )

        if assignment_conflict:
            raise ValidationError(
                "Assignments changed after this request was sent. "
                "It can no longer be accepted. You can decline it, "
                "or the requester can cancel and submit a new request."
            )

        timetable = check_exchange_timetable(
            requester=exchange.requester,
            partner=partner,
            offered_section=offered,
            wanted_section=wanted,
        )

        if timetable["blocking_issues"]:
            raise ValidationError([
                "This exchange cannot be accepted because "
                "the proposed timetables have unresolved issues.",
                *timetable["blocking_issues"],
            ])

        response_details["timetable_check"] = timetable

    previous_state = exchange.status

    exchange.partner_response = response
    exchange.partner_responded_at = timezone.now()

    if response == PartnerResponse.ACCEPTED:
        exchange.status = RequestStatus.PENDING_REVIEW
        action = "PARTNER_ACCEPTED"
    else:
        exchange.status = RequestStatus.DECLINED
        action = "PARTNER_DECLINED"

    exchange.save(
        update_fields=[
            "partner_response",
            "partner_responded_at",
            "status",
            "updated_at",
        ]
    )

    record_event(
        request=exchange,
        actor=partner,
        action=action,
        previous_state=previous_state,
        new_state=exchange.status,
        details=response_details,
    )

    notify_participants(
        exchange=exchange,
        kind=action,
        message=(
            f"Exchange #{exchange.pk}: your partner "
            f"{response.lower()} the request."
        ),
        recipients={exchange.requester_id},
    )

    return exchange