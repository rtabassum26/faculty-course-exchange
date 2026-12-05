"""Integrate AI assistance with request records and history."""

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from exchange.models import AIArtifact, ExchangeRequest
from exchange.permissions import require_faculty
from exchange.services.history import record_event
from exchange.states import RequestStatus

from .adapter import AIError
from .provider import GeminiAdapter
from .schemas import ExtractionResult, validate_extraction


EXTRACTION_PROMPT_VERSION = "extraction-v1"


def extract_request_fields(*, requester, request_id, adapter=None):
    """Generate candidates without holding database locks."""

    require_faculty(requester)

    exchange = ExchangeRequest.objects.get(pk=request_id)

    if exchange.requester_id != requester.pk:
        raise PermissionDenied("You can extract only your own request.")

    if exchange.status != RequestStatus.SUBMITTED:
        raise ValidationError(
            "Extraction is available only before a request is sent."
        )

    original_text = exchange.original_text
    adapter = GeminiAdapter() if adapter is None else adapter

    candidate_content = {}
    error_message = ""

    prompt_path = (
        settings.BASE_DIR
        / "exchange"
        / "ai"
        / "prompts"
        / "extraction.txt"
    )

    try:
        result = adapter.generate(
            prompt=prompt_path.read_text(encoding="utf-8"),
            payload={"original_text": original_text},
            schema=ExtractionResult,
        )
        validate_extraction(result, original_text)
        candidate_content = result.model_dump()
    except AIError as error:
        error_message = str(error)
    except OSError:
        error_message = (
            "The extraction prompt is unavailable. "
            "Please enter the request details manually."
        )

    return _store_extraction(
        requester=requester,
        request_id=request_id,
        original_text=original_text,
        adapter=adapter,
        candidate_content=candidate_content,
        error_message=error_message,
    )


@transaction.atomic
def _store_extraction(
    *,
    requester,
    request_id,
    original_text,
    adapter,
    candidate_content,
    error_message,
):
    """Store an attempt and apply candidates only to an unchanged draft."""

    exchange = ExchangeRequest.objects.select_for_update().get(
        pk=request_id,
    )

    if exchange.requester_id != requester.pk:
        raise PermissionDenied("You can extract only your own request.")

    if (
        exchange.status != RequestStatus.SUBMITTED
        or exchange.original_text != original_text
    ):
        error_message = (
            "The request changed while AI was running. "
            "The candidates were not applied."
        )

    succeeded = not error_message

    artifact = AIArtifact.objects.create(
        request=exchange,
        kind=AIArtifact.Kind.EXTRACTION,
        status=(
            AIArtifact.Status.SUCCESS
            if succeeded
            else AIArtifact.Status.FAILED
        ),
        provider=adapter.provider,
        model_version=adapter.model_version,
        prompt_version=EXTRACTION_PROMPT_VERSION,
        is_stub=adapter.is_stub,
        source_ids=[f"request:{exchange.pk}"],
        source_snapshot={
            "request_id": exchange.pk,
            "original_text": original_text,
        },
        candidate_content=candidate_content,
        error_message=error_message,
    )

    if succeeded:
        exchange.extracted_fields = candidate_content
        exchange.draft_fields = {}
        exchange.save(update_fields=["extracted_fields", "draft_fields", "updated_at"])

    record_event(
        request=exchange,
        actor=requester,
        action=(
            "AI_EXTRACTION_SUCCEEDED"
            if succeeded
            else "AI_EXTRACTION_FAILED"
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
