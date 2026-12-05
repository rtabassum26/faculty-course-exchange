"""Resolve extracted course information into authoritative records."""

import re

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from exchange.models import Course, ExchangeRequest
from exchange.permissions import require_faculty
from exchange.states import RequestStatus

from .confirmation import confirm_request
from .history import record_event
from .lookup import candidate_sections, own_sections


# Explicit naming variations, rather than unrestricted fuzzy matching.
COURSE_NAME_ALIASES = {
    "intro to programming": "introduction to programming",
    "intro programming": "introduction to programming",
    "oop": "object oriented programming",
    "computer networking": "computer networks",
}

WORD_VARIATIONS = {
    "structures": "structure",
    "algorithms": "algorithm",
    "systems": "system",
    "networks": "network",
    "databases": "database",
}


def normalize_course_code(value):
    """Ignore spaces, hyphens, and capitalization in course codes."""

    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def normalize_course_title(value):
    """Normalize punctuation and controlled singular/plural variations."""

    words = re.findall(r"[a-z0-9]+", str(value).casefold())
    title = " ".join(words)

    title = COURSE_NAME_ALIASES.get(title, title)

    return " ".join(
        WORD_VARIATIONS.get(word, word)
        for word in title.split()
    )


def draft_values(exchange):
    values = {
        name: (
            exchange.extracted_fields.get(name) or {}
        ).get("value") or ""
        for name in ("current_course", "desired_course", "reason")
    }

    values.update(exchange.draft_fields)
    return values


def match_courses(value, courses=None):
    """Match codes or normalized names without choosing ambiguously."""

    if not str(value).strip():
        return []

    catalog = Course.objects.all() if courses is None else courses

    normalized_code = normalize_course_code(value)
    normalized_title = normalize_course_title(value)

    return [
        course
        for course in catalog
        if (
            normalize_course_code(course.code) == normalized_code
            or normalize_course_title(course.title) == normalized_title
        )
    ]


def resolve_draft(*, requester, exchange):
    require_faculty(requester)

    if exchange.requester_id != requester.pk:
        raise PermissionDenied("This is not your request.")

    values = draft_values(exchange)
    issues = []

    offered = None
    desired = None
    active = None

    catalog = list(Course.objects.all())

    current_matches = match_courses(
        values["current_course"],
        courses=catalog,
    )

    desired_matches = match_courses(
        values["desired_course"],
        courses=catalog,
    )

    requester_sections = own_sections(requester=requester)
    possible_sections = requester_sections.none()
    candidates = requester_sections.none()

    if len(current_matches) != 1:
        issues.append(
            "Clarify the current course using its exact code or title."
        )
    else:
        current_course = current_matches[0]

        # Display the authoritative code while preserving raw AI output
        # in exchange.extracted_fields.
        values["current_course"] = current_course.code

        possible_sections = requester_sections.filter(
            course=current_course,
        )

        selected_id = values.get("requester_section_id")

        if not possible_sections.exists():
            issues.append(
                f"You are not currently assigned to "
                f"{current_course.code}."
            )

        elif selected_id:
            try:
                offered = possible_sections.filter(
                    pk=selected_id,
                ).first()
            except (TypeError, ValueError):
                offered = None

            if offered is None:
                issues.append(
                    "The selected section is not currently assigned "
                    "to you for this course. Please select your section."
                )

        elif possible_sections.count() == 1:
            offered = possible_sections.first()

        else:
            issues.append(
                f"You teach multiple sections of {current_course.code}. "
                "Please specify which section you want to exchange."
            )

    if len(desired_matches) != 1:
        issues.append(
            "Clarify the desired course using its exact code or title."
        )
    else:
        desired = desired_matches[0]
        values["desired_course"] = desired.code

    if not str(values["reason"]).strip():
        issues.append(
            "Add the missing reason before sending your request."
        )

    if offered and desired and offered.course_id == desired.pk:
        issues.append(
            "The desired course must differ from your current course."
        )

    if offered:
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

    if not issues and not active:
        candidates = candidate_sections(
            requester=requester,
            requester_section_id=offered.pk,
            desired_course_id=desired.pk,
        )

    return {
        "values": values,
        "issues": issues,
        "offered_section": offered,
        "desired_course": desired,
        "candidates": candidates,
        "possible_sections": possible_sections,
        "active_request": active,
    }


@transaction.atomic
def correct_draft(*, requester, request_id, values):
    require_faculty(requester)

    exchange = ExchangeRequest.objects.select_for_update().get(
        pk=request_id,
    )

    if exchange.requester_id != requester.pk:
        raise PermissionDenied("This is not your request.")

    if exchange.status != RequestStatus.SUBMITTED:
        raise ValidationError("A sent request cannot be edited.")

    exchange.draft_fields = values
    exchange.save(update_fields=["draft_fields", "updated_at"])

    record_event(
        request=exchange,
        actor=requester,
        action="DRAFT_CORRECTED",
        previous_state=exchange.status,
        new_state=exchange.status,
        details={"corrected_fields": values},
    )

    return exchange


@transaction.atomic
def send_to_partner(*, requester, request_id, partner_section_id):
    """Resolve again on POST instead of trusting submitted course fields."""

    require_faculty(requester)

    exchange = ExchangeRequest.objects.select_for_update().get(
        pk=request_id,
    )

    if exchange.requester_id != requester.pk:
        raise PermissionDenied("This is not your request.")

    if exchange.status != RequestStatus.SUBMITTED:
        raise ValidationError(
            "This request has already been sent or closed."
        )

    resolved = resolve_draft(
        requester=requester,
        exchange=exchange,
    )

    if resolved["issues"]:
        raise ValidationError(resolved["issues"])

    if resolved["active_request"]:
        raise ValidationError(
            "An exchange request is already active for this course."
        )

    if not resolved["candidates"].filter(
        pk=partner_section_id,
    ).exists():
        raise ValidationError(
            "This partner section is no longer available."
        )

    return confirm_request(
        requester=requester,
        request_id=request_id,
        requester_section_id=resolved["offered_section"].pk,
        partner_section_id=partner_section_id,
        desired_course_id=resolved["desired_course"].pk,
        reason=resolved["values"]["reason"],
    )