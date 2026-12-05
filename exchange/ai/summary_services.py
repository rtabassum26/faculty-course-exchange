"""Retrieve review records and generate versioned, cited summaries."""

import json

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from pydantic import ValidationError as SchemaValidationError

from exchange.models import AIArtifact, CourseSection, ExchangeRequest
from exchange.permissions import require_coordinator
from exchange.services.history import record_event
from exchange.states import PartnerResponse, RequestStatus

from .adapter import AIError
from .provider import GeminiAdapter
from .summary_schemas import ReviewSummary, validate_summary


SUMMARY_PROMPT_VERSION = "summary-v1"


@transaction.atomic
def read_review_sources(*, coordinator, request_id):
    """Take a consistent snapshot, releasing locks before AI generation."""

    require_coordinator(coordinator)

    exchange = (
        ExchangeRequest.objects.select_for_update()
        .get(pk=request_id)
    )

    sections = list(
        CourseSection.objects.select_for_update()
        .filter(pk__in=[
            exchange.requester_section_id,
            exchange.partner_section_id,
        ])
        .order_by("pk")
    )

    sources = {
        f"request:{exchange.pk}": {
            "request_id": exchange.pk,
            "status": exchange.status,
            "requester": exchange.requester.username,
            "partner": (
                exchange.partner.username
                if exchange.partner_id
                else None
            ),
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
            "responded_at": (
                exchange.partner_responded_at.isoformat()
                if exchange.partner_responded_at
                else None
            ),
        },
    }

    for section in sections:
        sources[f"section:{section.pk}"] = {
            "section_id": section.section_id,
            "course": section.course.code,
            "course_title": section.course.title,
            "semester": section.semester,
            "current_owner": section.assigned_faculty.username,
            "assignment_version": section.assignment_version,
            "weekday": section.get_weekday_display() if section.weekday is not None else None,
            "start_time": section.start_time.isoformat() if section.start_time else None,
            "end_time": section.end_time.isoformat() if section.end_time else None,
        }

    return sources


def generate_review_summary(*, coordinator, request_id, adapter=None):
    """Generate from retrieved sources without holding database locks."""

    sources = read_review_sources(
        coordinator=coordinator,
        request_id=request_id,
    )

    request_source = sources[f"request:{request_id}"]
    consent_source = sources[f"consent:{request_id}"]

    if (
        request_source["status"] != RequestStatus.PENDING_REVIEW
        or consent_source["partner_response"] != PartnerResponse.ACCEPTED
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
        result = adapter.generate(
            prompt=prompt_path.read_text(encoding="utf-8"),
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
    """Recheck the snapshot and atomically record the AI attempt."""

    # These locks remain held until this outer transaction finishes.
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


def review_summary_context(*, coordinator, request_id):
    """Display an existing valid summary only while its sources match."""

    sources = read_review_sources(
        coordinator=coordinator,
        request_id=request_id,
    )

    artifact = AIArtifact.objects.filter(
        request_id=request_id,
        kind=AIArtifact.Kind.SUMMARY,
        status=AIArtifact.Status.SUCCESS,
    ).first()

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
            {
                "source_id": source_id,
                "content": json.dumps(
                    content,
                    indent=2,
                    ensure_ascii=False,
                ),
            }
            for source_id, content in sources.items()
        ],
    }