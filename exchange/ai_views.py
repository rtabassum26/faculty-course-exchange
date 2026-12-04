"""Authenticated browser endpoints for AI assistance."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from exchange.ai.services import extract_request_fields
from exchange.models import AIArtifact, ExchangeRequest
from exchange.permissions import require_faculty


@login_required
@require_POST
def request_extract(request, request_id):
    require_faculty(request.user)

    exchange = get_object_or_404(
        ExchangeRequest,
        pk=request_id,
        requester=request.user,
    )

    try:
        artifact = extract_request_fields(
            requester=request.user,
            request_id=exchange.pk,
        )
    except ValidationError as error:
        for message in error.messages:
            messages.error(request, message)
    else:
        if artifact.status == AIArtifact.Status.SUCCESS:
            messages.success(
                request,
                "AI candidates are ready. Review the source quotes "
                "and confirm your choices below.",
            )
        else:
            messages.warning(
                request,
                artifact.error_message
                + " You can continue manually. "
                "Earlier validated candidates, if any, remain visible.",
            )

    return redirect("exchange:request_confirm", request_id=exchange.pk)