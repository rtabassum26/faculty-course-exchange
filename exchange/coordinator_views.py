"""Coordinator review and decision endpoints."""

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from exchange.ai.summary_services import review_summary_context
from exchange.coordinator_forms import DecisionForm
from exchange.models import Decision, ExchangeRequest
from exchange.permissions import require_coordinator
from exchange.services.decisions import decide_request
from exchange.states import RequestStatus


logger = logging.getLogger(__name__)


def _get_exchange(request_id):
    return get_object_or_404(
        ExchangeRequest.objects.select_related(
            "requester",
            "partner",
            "requester_section__course",
            "requester_section__assigned_faculty",
            "partner_section__course",
            "partner_section__assigned_faculty",
        ),
        pk=request_id,
    )


def _render_review(request, exchange, form=None, status=200):
    context = {
        "exchange": exchange,
        "form": DecisionForm() if form is None else form,
        "can_decide": exchange.status == RequestStatus.PENDING_REVIEW,
        "decision": Decision.objects.filter(request=exchange).first(),
        "history": exchange.history.select_related("actor"),
    }

    context.update(
        review_summary_context(
            coordinator=request.user,
            request_id=exchange.pk,
        )
    )

    return render(
        request,
        "exchange/review.html",
        context,
        status=status,
    )


@login_required
@require_GET
def request_review(request, request_id):
    require_coordinator(request.user)

    exchange = _get_exchange(request_id)
    return _render_review(request, exchange)


@login_required
@require_POST
def request_decide(request, request_id):
    require_coordinator(request.user)

    exchange = _get_exchange(request_id)
    form = DecisionForm(request.POST)

    if not form.is_valid():
        return _render_review(request, exchange, form=form)

    try:
        result = decide_request(
            coordinator=request.user,
            request_id=exchange.pk,
            action=form.cleaned_data["action"],
            reason=form.cleaned_data.get("reason", ""),
        )
    except ValidationError as error:
        for message in error.messages:
            form.add_error(None, message)

        exchange = _get_exchange(request_id)
        return _render_review(
            request,
            exchange,
            form=form,
            status=409,
        )
    except DatabaseError:
        logger.exception(
            "Coordinator decision failed for request %s",
            exchange.pk,
        )
        form.add_error(
            None,
            "The decision could not be saved. "
            "No partial exchange was committed. Please refresh and retry.",
        )
        return _render_review(
            request,
            exchange,
            form=form,
            status=503,
        )

    if result.status == RequestStatus.CONFLICTED:
        messages.warning(
            request,
            "Approval blocked: assignments changed after confirmation.",
        )
    else:
        messages.success(
            request,
            f"Request #{result.pk}: {result.get_status_display()}.",
        )

    return redirect("exchange:request_review", request_id=result.pk)