"""Coordinator-only summary generation endpoint."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from exchange.ai.summary_services import generate_review_summary
from exchange.models import AIArtifact, ExchangeRequest
from exchange.permissions import require_coordinator


@login_required
@require_POST
def request_summary(request, request_id):
    require_coordinator(request.user)

    exchange = get_object_or_404(ExchangeRequest, pk=request_id)

    try:
        artifact = generate_review_summary(
            coordinator=request.user,
            request_id=exchange.pk,
        )
    except ValidationError as error:
        for message in error.messages:
            messages.error(request, message)
    else:
        if artifact.status == AIArtifact.Status.SUCCESS:
            messages.success(
                request,
                "AI summary generated. Verify its statements "
                "against the cited sources.",
            )
        else:
            messages.warning(
                request,
                artifact.error_message
                + " Original records remain available for human review.",
            )

    return redirect("exchange:request_review", request_id=exchange.pk)