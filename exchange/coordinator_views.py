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
from exchange.services.timetable import check_exchange_timetable
from exchange.states import PartnerResponse, RequestStatus


logger = logging.getLogger(__name__)


REVIEWABLE_STATUSES = [
    RequestStatus.PENDING_REVIEW,
    RequestStatus.APPROVED,
    RequestStatus.REJECTED,
    RequestStatus.CONFLICTED,
    RequestStatus.CANCELLED,
]


def _get_exchange(request_id):
    """Retrieve only requests that reached coordinator review."""

    queryset = ExchangeRequest.objects.filter(
        status__in=REVIEWABLE_STATUSES,
        partner_response=PartnerResponse.ACCEPTED,
        partner_responded_at__isnull=False,
        confirmed_at__isnull=False,
    ).select_related(
        "requester",
        "partner",
        "requester_section__course",
        "requester_section__assigned_faculty",
        "partner_section__course",
        "partner_section__assigned_faculty",
    )

    return get_object_or_404(queryset, pk=request_id)


def _blocked_timetable(message):
    return {
        "new_conflicts": [],
        "existing_conflicts": [],
        "missing_schedules": [],
        "blocking_issues": [message],
    }


def _timetable_preview(exchange):
    """Preview the current proposed exchange without changing records."""

    if exchange.status != RequestStatus.PENDING_REVIEW:
        return None

    if (
        exchange.partner_id is None
        or exchange.requester_section_id is None
        or exchange.partner_section_id is None
        or exchange.expected_requester_version is None
        or exchange.expected_partner_version is None
    ):
        return _blocked_timetable(
            "Exchange details are incomplete. "
            "The proposed timetable cannot be verified."
        )

    offered = exchange.requester_section
    wanted = exchange.partner_section

    if (
        offered.assigned_faculty_id != exchange.requester_id
        or wanted.assigned_faculty_id != exchange.partner_id
        or offered.assignment_version != exchange.expected_requester_version
        or wanted.assignment_version != exchange.expected_partner_version
        or wanted.course_id != exchange.desired_course_id
    ):
        return _blocked_timetable(
            "Current assignments no longer match the confirmed exchange. "
            "Approval requires a new request using current assignments."
        )

    try:
        return check_exchange_timetable(
            requester=exchange.requester,
            partner=exchange.partner,
            offered_section=offered,
            wanted_section=wanted,
        )
    except ValidationError as error:
        return _blocked_timetable(" ".join(error.messages))


def _render_review(request, exchange, form=None, status=200):
    timetable = _timetable_preview(exchange)
    pending_review = exchange.status == RequestStatus.PENDING_REVIEW

    context = {
        "exchange": exchange,
        "form": DecisionForm() if form is None else form,
        "can_decide": pending_review,
        "can_approve": (
            pending_review
            and timetable is not None
            and not timetable["blocking_issues"]
        ),
        "decision": (
            Decision.objects.filter(request=exchange)
            .select_related("coordinator")
            .first()
        ),
        "timetable": timetable,
    }

    # Audit events will be displayed on a separate coordinator-only page.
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
        return _render_review(
            request,
            exchange,
            form=form,
        )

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
            "No partial exchange was committed. "
            "Please refresh and retry.",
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

    return redirect(
        "exchange:request_review",
        request_id=result.pk,
    )