"""Resolve AI-extracted course names into authoritative database records."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from exchange.models import Course, ExchangeRequest
from exchange.permissions import require_faculty
from exchange.states import RequestStatus
from .confirmation import confirm_request
from .history import record_event
from .lookup import candidate_sections, own_sections


def draft_values(exchange):
    values = {
        name: (exchange.extracted_fields.get(name) or {}).get("value") or ""
        for name in ("current_course", "desired_course", "reason")
    }
    values.update(exchange.draft_fields)
    return values


def match_courses(value):
    """Exact course code/title matching; never guess with fuzzy matches."""
    normalized = " ".join(str(value).split()).casefold()
    return [course for course in Course.objects.all() if normalized and (
        course.code.casefold() == normalized
        or " ".join(course.title.split()).casefold() == normalized
    )]


def resolve_draft(*, requester, exchange):
    require_faculty(requester)
    if exchange.requester_id != requester.pk:
        raise PermissionDenied("This is not your request.")

    values = draft_values(exchange)
    issues = []
    offered = desired = active = None
    current_matches = match_courses(values["current_course"])
    desired_matches = match_courses(values["desired_course"])
    possible_sections = own_sections(requester=requester).none()

    if len(current_matches) != 1:
        issues.append("Clarify the current course using its exact code or title.")
    else:
        possible_sections = own_sections(requester=requester).filter(course=current_matches[0])
        selected_id = values.get("requester_section_id")
        if selected_id:
            offered = possible_sections.filter(pk=selected_id).first()
        elif possible_sections.count() == 1:
            offered = possible_sections.first()
        if offered is None:
            issues.append("Select your section because this course is missing or has multiple assignments.")

    if len(desired_matches) != 1:
        issues.append("Clarify the desired course using its exact code or title.")
    else:
        desired = desired_matches[0]
    if not str(values["reason"]).strip():
        issues.append("Add the missing reason before sending your request.")
    if offered and desired and offered.course_id == desired.pk:
        issues.append("The desired course must differ from your current course.")

    candidates = own_sections(requester=requester).none()
    if offered:
        active = ExchangeRequest.objects.filter(
            requester=requester, requester_section__course_id=offered.course_id,
            requester_section__semester=offered.semester,
            status__in=[RequestStatus.AWAITING_PARTNER, RequestStatus.PENDING_REVIEW],
        ).exclude(pk=exchange.pk).first()
    if not issues and not active:
        candidates = candidate_sections(
            requester=requester, requester_section_id=offered.pk,
            desired_course_id=desired.pk,
        )

    return dict(values=values, issues=issues, offered_section=offered,
                desired_course=desired, candidates=candidates,
                possible_sections=possible_sections, active_request=active)


@transaction.atomic
def correct_draft(*, requester, request_id, values):
    require_faculty(requester)
    exchange = ExchangeRequest.objects.select_for_update().get(pk=request_id)
    if exchange.requester_id != requester.pk:
        raise PermissionDenied("This is not your request.")
    if exchange.status != RequestStatus.SUBMITTED:
        raise ValidationError("A sent request cannot be edited.")
    exchange.draft_fields = values
    exchange.save(update_fields=["draft_fields", "updated_at"])
    record_event(request=exchange, actor=requester, action="DRAFT_CORRECTED",
                 previous_state=exchange.status, new_state=exchange.status,
                 details={"corrected_fields": values})
    return exchange


@transaction.atomic
def send_to_partner(*, requester, request_id, partner_section_id):
    """Resolve again on POST; ignore client-supplied course/reason fields."""
    require_faculty(requester)
    exchange = ExchangeRequest.objects.select_for_update().get(pk=request_id)
    if exchange.requester_id != requester.pk:
        raise PermissionDenied("This is not your request.")
    if exchange.status != RequestStatus.SUBMITTED:
        raise ValidationError("This request has already been sent or closed.")
    resolved = resolve_draft(requester=requester, exchange=exchange)
    if resolved["issues"]:
        raise ValidationError(resolved["issues"])
    if resolved["active_request"]:
        raise ValidationError("An exchange request is already active for this course.")
    if not resolved["candidates"].filter(pk=partner_section_id).exists():
        raise ValidationError("This partner section is no longer available.")
    return confirm_request(
        requester=requester, request_id=request_id,
        requester_section_id=resolved["offered_section"].pk,
        partner_section_id=partner_section_id,
        desired_course_id=resolved["desired_course"].pk,
        reason=resolved["values"]["reason"],
    )
