"""Validate and send one faculty exchange request."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from exchange.models import CourseSection, ExchangeRequest
from exchange.permissions import require_faculty
from exchange.states import RequestStatus

from .history import record_event
from .notifications import notify_participants
from .timetable import (
    check_exchange_timetable,
    lock_faculty_timetables,
)


@transaction.atomic
def confirm_request(
    *,
    requester,
    request_id,
    requester_section_id,
    partner_section_id,
    desired_course_id,
    reason,
):
    """Send only after checking ownership, active requests, and timetables."""

    require_faculty(requester)

    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError("Please provide a reason for the exchange.")

    exchange = ExchangeRequest.objects.select_for_update().get(
        pk=request_id,
    )

    if exchange.requester_id != requester.pk:
        raise PermissionDenied("You can confirm only your own request.")

    if exchange.status != RequestStatus.SUBMITTED:
        raise ValidationError(
            "This request has already been sent or closed. "
            "Create a new request to propose a different exchange."
        )

    if requester_section_id == partner_section_id:
        raise ValidationError("Select two different sections.")

    # Identify the proposed partner before acquiring faculty locks.
    partner_id = (
        CourseSection.objects.filter(pk=partner_section_id)
        .values_list("assigned_faculty_id", flat=True)
        .first()
    )

    if partner_id is None:
        raise ValidationError(
            "The requested partner section no longer exists."
        )

    if partner_id == requester.pk:
        raise ValidationError(
            "Select a section assigned to another faculty member."
        )

    # Use the same lock order as coordinator approval.
    # This also serializes separate sends by the same requester.
    lock_faculty_timetables(requester.pk, partner_id)

    sections = list(
        CourseSection.objects.select_for_update()
        .filter(
            pk__in=[
                requester_section_id,
                partner_section_id,
            ]
        )
        .order_by("pk")
    )

    by_id = {section.pk: section for section in sections}

    offered = by_id.get(requester_section_id)
    wanted = by_id.get(partner_section_id)

    if offered is None or wanted is None:
        raise ValidationError("One or both sections no longer exist.")

    if offered.assigned_faculty_id != requester.pk:
        raise ValidationError(
            "The offered section is not currently assigned to you."
        )

    # An assignment might have changed between the initial lookup
    # and acquisition of the faculty locks.
    if wanted.assigned_faculty_id != partner_id:
        raise ValidationError(
            "The partner assignment changed. "
            "Refresh the matching faculty list and try again."
        )

    active = (
        ExchangeRequest.objects.filter(
            requester=requester,
            requester_section__course_id=offered.course_id,
            requester_section__semester=offered.semester,
            status__in=[
                RequestStatus.AWAITING_PARTNER,
                RequestStatus.PENDING_REVIEW,
            ],
        )
        .exclude(pk=exchange.pk)
        .first()
    )

    if active:
        raise ValidationError(
            f"Request #{active.pk} is already active for this course. "
            "Wait for its outcome or cancel it before sending another request."
        )

    if offered.semester != wanted.semester:
        raise ValidationError(
            "Both sections must belong to the same semester."
        )

    if wanted.course_id != desired_course_id:
        raise ValidationError(
            "The selected section does not match the desired course."
        )

    if offered.course_id == wanted.course_id:
        raise ValidationError(
            "The desired course must differ from your current course."
        )

    partner = wanted.assigned_faculty

    if (
        not partner.is_active
        or not partner.groups.filter(name="Faculty").exists()
    ):
        raise ValidationError(
            "The selected partner is not an active faculty member."
        )

    timetable = check_exchange_timetable(
        requester=requester,
        partner=partner,
        offered_section=offered,
        wanted_section=wanted,
    )

    if timetable["blocking_issues"]:
        raise ValidationError([
            "This request cannot be sent because the proposed "
            "timetables have unresolved issues.",
            *timetable["blocking_issues"],
        ])

    exchange.desired_course_id = desired_course_id
    exchange.requester_section = offered
    exchange.partner = partner
    exchange.partner_section = wanted

    exchange.expected_requester_version = offered.assignment_version
    exchange.expected_partner_version = wanted.assignment_version

    exchange.confirmed_fields = {
        "current_course": offered.course.code,
        "desired_course": wanted.course.code,
        "reason": reason.strip(),
    }

    exchange.confirmed_at = timezone.now()
    exchange.status = RequestStatus.AWAITING_PARTNER

    exchange.save(
        update_fields=[
            "desired_course",
            "requester_section",
            "partner",
            "partner_section",
            "expected_requester_version",
            "expected_partner_version",
            "confirmed_fields",
            "confirmed_at",
            "status",
            "updated_at",
        ]
    )

    record_event(
        request=exchange,
        actor=requester,
        action="EXCHANGE_CONFIRMED",
        previous_state=RequestStatus.SUBMITTED,
        new_state=RequestStatus.AWAITING_PARTNER,
        details={
            "confirmed_fields": exchange.confirmed_fields,
            "requester_section": offered.section_id,
            "partner_section": wanted.section_id,
            "partner_id": partner.pk,
            "expected_requester_version": offered.assignment_version,
            "expected_partner_version": wanted.assignment_version,
            "timetable_check": timetable,
        },
    )

    notify_participants(
        exchange=exchange,
        kind="REQUEST_RECEIVED",
        message=(
            f"{requester.get_full_name() or requester.username} "
            f"sent you exchange #{exchange.pk}."
        ),
        recipients={partner.pk},
    )

    return exchange