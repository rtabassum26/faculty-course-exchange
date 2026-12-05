"""Retrieve authorized review records and generate cited summaries."""

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from pydantic import ValidationError as SchemaValidationError

from exchange.models import AIArtifact, CourseSection, ExchangeRequest
from exchange.permissions import require_coordinator
from exchange.services.history import record_event
from exchange.services.timetable import (
    check_exchange_timetable,
    lock_faculty_timetables,
)
from exchange.states import PartnerResponse, RequestStatus

from .adapter import AIError
from .provider import GeminiAdapter
from .summary_schemas import ReviewSummary, validate_summary


SUMMARY_PROMPT_VERSION = "summary-v2"

REVIEWABLE_STATUSES = {
    RequestStatus.PENDING_REVIEW,
    RequestStatus.APPROVED,
    RequestStatus.REJECTED,
    RequestStatus.CONFLICTED,
    RequestStatus.CANCELLED,
}


def _display_name(user):
    return user.get_full_name() or user.username


def _section_record(section):
    """Serialize a section for internal source snapshots."""

    return {
        "section_id": section.section_id,
        "course": section.course.code,
        "course_title": section.course.title,
        "semester": section.semester,
        "current_owner": section.assigned_faculty.username,
        "current_owner_name": _display_name(section.assigned_faculty),
        "assignment_version": section.assignment_version,
        "weekday": (
            section.get_weekday_display()
            if section.weekday is not None
            else None
        ),
        "start_time": (
            section.start_time.isoformat()
            if section.start_time
            else None
        ),
        "end_time": (
            section.end_time.isoformat()
            if section.end_time
            else None
        ),
    }


def _timetable_record(exchange, sections):
    """Include current schedules and deterministic findings for the AI."""

    by_id = {section.pk: section for section in sections}
    offered = by_id.get(exchange.requester_section_id)
    wanted = by_id.get(exchange.partner_section_id)

    record = {
        "assessment": "Not applicable after a final outcome.",
        "blocking_issues": [],
        "new_conflicts": [],
        "existing_conflicts": [],
        "missing_schedules": [],
        "current_sections": [
            _section_record(section)
            for section in sections
        ],
    }

    # Applying the proposed swap again after approval would reverse it.
    if exchange.status != RequestStatus.PENDING_REVIEW:
        return record

    assignments_match = (
        offered is not None
        and wanted is not None
        and offered.pk != wanted.pk
        and offered.assigned_faculty_id == exchange.requester_id
        and wanted.assigned_faculty_id == exchange.partner_id
        and offered.assignment_version
        == exchange.expected_requester_version
        and wanted.assignment_version
        == exchange.expected_partner_version
        and offered.semester == wanted.semester
        and wanted.course_id == exchange.desired_course_id
    )

    if not assignments_match:
        record["assessment"] = "Approval blocked."
        record["blocking_issues"] = [
            "Current assignments no longer match the confirmed exchange."
        ]
        return record

    try:
        report = check_exchange_timetable(
            requester=exchange.requester,
            partner=exchange.partner,
            offered_section=offered,
            wanted_section=wanted,
        )
    except ValidationError as error:
        record["assessment"] = "Approval blocked."
        record["blocking_issues"] = error.messages
        return record

    for name in (
        "blocking_issues",
        "new_conflicts",
        "existing_conflicts",
        "missing_schedules",
    ):
        record[name] = report[name]

    record["assessment"] = (
        "Approval blocked by timetable checks."
        if record["blocking_issues"]
        else "No new timetable overlaps detected for either faculty."
    )

    return record


@transaction.atomic
def read_review_sources(*, coordinator, request_id):
    """Snapshot accepted requests and both faculty timetables."""

    require_coordinator(coordinator)

    exchange = ExchangeRequest.objects.select_for_update().get(
        pk=request_id,
    )

    if (
        exchange.status not in REVIEWABLE_STATUSES
        or exchange.partner_response != PartnerResponse.ACCEPTED
        or exchange.partner_responded_at is None
        or exchange.confirmed_at is None
        or exchange.partner_id is None
        or exchange.requester_section_id is None
        or exchange.partner_section_id is None
    ):
        raise PermissionDenied(
            "This request is not available for coordinator review."
        )

    # Follow the same faculty-before-sections locking order as approval.
    lock_faculty_timetables(
        exchange.requester_id,
        exchange.partner_id,
    )

    involved_sections = list(
        CourseSection.objects.select_for_update()
        .filter(
            pk__in=[
                exchange.requester_section_id,
                exchange.partner_section_id,
            ]
        )
        .order_by("pk")
    )

    semesters = {
        section.semester for section in involved_sections
    }

    # Include the full affected schedules so changes invalidate old summaries.
    sections = list(
        CourseSection.objects.select_for_update()
        .filter(
            semester__in=semesters,
            assigned_faculty_id__in=[
                exchange.requester_id,
                exchange.partner_id,
            ],
        )
        .order_by("pk")
    )

    by_id = {section.pk: section for section in sections}
    for section in involved_sections:
        by_id.setdefault(section.pk, section)

    sections = sorted(by_id.values(), key=lambda section: section.pk)

    sources = {
        f"request:{exchange.pk}": {
            "request_id": exchange.pk,
            "status": exchange.status,
            "status_label": exchange.get_status_display(),
            "requester": exchange.requester.username,
            "requester_name": _display_name(exchange.requester),
            "partner": exchange.partner.username,
            "partner_name": _display_name(exchange.partner),
            "original_text": exchange.original_text,
            "confirmed_fields": exchange.confirmed_fields,
            "requester_section_id": exchange.requester_section_id,
            "partner_section_id": exchange.partner_section_id,
            "expected_requester_version": (
                exchange.expected_requester_version
            ),
            "expected_partner_version": (
                exchange.expected_partner_version
            ),
        },
        f"consent:{exchange.pk}": {
            "partner_response": exchange.partner_response,
            "response_label": exchange.get_partner_response_display(),
            "responded_at": exchange.partner_responded_at.isoformat(),
        },
    }

    for section in involved_sections:
        sources[f"section:{section.pk}"] = _section_record(section)

    sources[f"timetable:{exchange.pk}"] = _timetable_record(
        exchange,
        sections,
    )

    return sources


def generate_review_summary(*, coordinator, request_id, adapter=None):
    """Generate from retrieved sources without holding database locks."""

    sources = read_review_sources(
        coordinator=coordinator,
        request_id=request_id,
    )

    if sources[f"request:{request_id}"]["status"] != (
        RequestStatus.PENDING_REVIEW
    ):
        raise ValidationError(
            "Summaries are available after partner acceptance "
            "and before a final decision."
        )

    adapter = GeminiAdapter() if adapter is None else adapter
    candidate_content = {}
    error_message = ""

    prompt_path = (
        settings.BASE_DIR
        / "exchange"
        / "ai"
        / "prompts"
        / "summary.txt"
    )

    try:
        prompt = prompt_path.read_text(encoding="utf-8")
        prompt += (
            "\n\nTimetable assessments are computed by application rules. "
            "Explain their recorded findings without recalculating them. "
            "Cite the timetable source when describing scheduling safety. "
            "Do not claim an exchange is safe when blocking issues exist. "
            "Distinguish existing overlaps from new overlaps. "
            "Use faculty names when available. "
            "You cannot approve, reject, or modify an exchange."
        )

        result = adapter.generate(
            prompt=prompt,
            payload={"sources": sources},
            schema=ReviewSummary,
        )
        validate_summary(result, sources)
        candidate_content = result.model_dump()
    except AIError as error:
        error_message = str(error)
    except OSError:
        error_message = "The summary prompt is unavailable."

    return _store_summary(
        coordinator=coordinator,
        request_id=request_id,
        sources=sources,
        adapter=adapter,
        candidate_content=candidate_content,
        error_message=error_message,
    )


@transaction.atomic
def _store_summary(
    *,
    coordinator,
    request_id,
    sources,
    adapter,
    candidate_content,
    error_message,
):
    """Reject stale output and record the AI attempt atomically."""

    current_sources = read_review_sources(
        coordinator=coordinator,
        request_id=request_id,
    )

    if current_sources != sources:
        error_message = (
            "Review records changed while AI was running. "
            "The summary was not accepted."
        )

    succeeded = not error_message

    artifact = AIArtifact.objects.create(
        request_id=request_id,
        kind=AIArtifact.Kind.SUMMARY,
        status=(
            AIArtifact.Status.SUCCESS
            if succeeded
            else AIArtifact.Status.FAILED
        ),
        provider=adapter.provider,
        model_version=adapter.model_version,
        prompt_version=SUMMARY_PROMPT_VERSION,
        is_stub=adapter.is_stub,
        source_ids=list(sources),
        source_snapshot=sources,
        candidate_content=candidate_content,
        error_message=error_message,
    )

    exchange = ExchangeRequest.objects.get(pk=request_id)

    record_event(
        request=exchange,
        actor=coordinator,
        action=(
            "AI_SUMMARY_SUCCEEDED"
            if succeeded
            else "AI_SUMMARY_FAILED"
        ),
        previous_state=exchange.status,
        new_state=exchange.status,
        details={
            "artifact_id": artifact.pk,
            "provider": adapter.provider,
            "model_version": adapter.model_version,
        },
    )

    return artifact


def _readable_source(source_id, record):
    """Prepare labeled text for display, keeping JSON internal."""

    kind = source_id.split(":", 1)[0]
    notes = []

    if kind == "request":
        confirmed = record["confirmed_fields"]
        title = "Confirmed exchange request"
        fields = [
            ("Request", f"#{record['request_id']}"),
            ("Status", record["status_label"]),
            (
                "Requester",
                f"{record['requester_name']} ({record['requester']})",
            ),
            (
                "Partner",
                f"{record['partner_name']} ({record['partner']})",
            ),
            ("Current course", confirmed.get("current_course", "—")),
            ("Desired course", confirmed.get("desired_course", "—")),
            ("Confirmed reason", confirmed.get("reason", "—")),
        ]
    elif kind == "consent":
        title = "Partner consent"
        fields = [
            ("Response", record["response_label"]),
            ("Recorded at", record["responded_at"]),
        ]
    elif kind == "section":
        title = f"Teaching section {record['section_id']}"
        fields = [
            ("Course", f"{record['course']} — {record['course_title']}"),
            ("Semester", record["semester"]),
            (
                "Current faculty",
                f"{record['current_owner_name']} "
                f"({record['current_owner']})",
            ),
            ("Day", record["weekday"] or "Not scheduled"),
            (
                "Time",
                (
                    f"{record['start_time']} – {record['end_time']}"
                    if record["start_time"] and record["end_time"]
                    else "Not scheduled"
                ),
            ),
        ]
    else:
        title = "Verified timetable checks"
        fields = [("Assessment", record["assessment"])]
        notes.extend(record["blocking_issues"])
        notes.extend(
            f"Existing overlap: {item['message']}"
            for item in record["existing_conflicts"]
        )

    lines = [
        f"{label}: {value}"
        for label, value in fields
    ]
    lines.extend(notes)

    return {
        "source_id": source_id,
        "title": title,
        "fields": [
            {"label": label, "value": value}
            for label, value in fields
        ],
        "notes": notes,
        # Keeps the current template working until its next update.
        "content": "\n".join(lines),
    }


def review_summary_context(*, coordinator, request_id):
    """Display a validated summary only while its sources still match."""

    sources = read_review_sources(
        coordinator=coordinator,
        request_id=request_id,
    )

    artifact = AIArtifact.objects.filter(
        request_id=request_id,
        kind=AIArtifact.Kind.SUMMARY,
        status=AIArtifact.Status.SUCCESS,
    ).order_by("-created_at", "-pk").first()

    stale = bool(artifact and artifact.source_snapshot != sources)
    statements = []

    if artifact and not stale:
        try:
            result = ReviewSummary.model_validate(
                artifact.candidate_content,
            )
            validate_summary(result, sources)
            statements = result.model_dump()["statements"]
        except (SchemaValidationError, AIError):
            stale = True

    return {
        "summary_artifact": artifact,
        "summary_statements": statements,
        "summary_stale": stale,
        "summary_sources": [
            _readable_source(source_id, record)
            for source_id, record in sources.items()
        ],
    }