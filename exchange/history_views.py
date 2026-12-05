"""Coordinator-only exchange activity history."""

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render
from django.views.decorators.http import require_GET

from exchange.models import HistoryEvent
from exchange.permissions import require_coordinator
from exchange.states import RequestStatus
from exchange.views import visible_requests


EVENT_LABELS = {
    "REQUEST_SUBMITTED": "Draft created",
    "AI_EXTRACTION_SUCCEEDED": "AI extracted request details",
    "AI_EXTRACTION_FAILED": "AI extraction failed",
    "DRAFT_CORRECTED": "Request details corrected",
    "EXCHANGE_CONFIRMED": "Exchange sent to partner",
    "PARTNER_ACCEPTED": "Partner accepted the exchange",
    "PARTNER_DECLINED": "Partner declined the exchange",
    "AI_SUMMARY_SUCCEEDED": "AI review summary generated",
    "AI_SUMMARY_FAILED": "AI review summary failed",
    "REQUEST_APPROVED": "Coordinator approved the exchange",
    "REQUEST_REJECTED": "Coordinator rejected the exchange",
    "APPROVAL_CONFLICT": "Approval blocked by changed assignments",
    "REQUEST_CANCELLED": "Requester cancelled the exchange",
}


def _state_label(value):
    """Keep internal state codes out of the displayed history."""

    if not value:
        return ""

    if value == RequestStatus.SUBMITTED:
        return "Draft"

    return dict(RequestStatus.choices).get(
        value,
        value.replace("_", " ").capitalize(),
    )


def _history_row(event):
    """Prepare readable metadata without exposing raw audit JSON."""

    actor = event.actor

    return {
        "created_at": event.created_at,
        "request_id": event.request_id,
        "action_label": EVENT_LABELS.get(
            event.action,
            event.action.replace("_", " ").capitalize(),
        ),
        "actor_name": (
            actor.get_full_name() or actor.username
            if actor
            else "System"
        ),
        "actor_id": actor.username if actor else "",
        "previous_state": _state_label(event.previous_state),
        "new_state": _state_label(event.new_state),
        "state_changed": (
            event.previous_state != event.new_state
            and bool(event.new_state)
        ),
    }


@login_required
@require_GET
def history(request):
    require_coordinator(request.user)

    # Private drafts and exchanges awaiting partner acceptance stay excluded.
    reviewable_requests = visible_requests(request.user)

    events = (
        HistoryEvent.objects
        .filter(request_id__in=reviewable_requests.values("pk"))
        .select_related("actor")
        .order_by("-created_at", "-pk")
    )

    query = request.GET.get("q", "").strip()[:150]
    selected_action = request.GET.get("action", "").strip()

    if query:
        search = (
            Q(actor__username__icontains=query)
            | Q(actor__first_name__icontains=query)
            | Q(actor__last_name__icontains=query)
        )

        # Support searches such as "22" or "#22".
        request_number = query.removeprefix("#")
        if (
            request_number.isascii()
            and request_number.isdigit()
            and len(request_number) <= 18
        ):
            search |= Q(request_id=int(request_number))

        events = events.filter(search)

    if selected_action in EVENT_LABELS:
        events = events.filter(action=selected_action)
    else:
        selected_action = ""

    page = Paginator(events, 25).get_page(
        request.GET.get("page"),
    )

    filter_parameters = request.GET.copy()
    filter_parameters.pop("page", None)

    return render(
        request,
        "exchange/history.html",
        {
            "history_rows": [
                _history_row(event)
                for event in page.object_list
            ],
            "page_obj": page,
            "query": query,
            "selected_action": selected_action,
            "action_choices": sorted(
                EVENT_LABELS.items(),
                key=lambda item: item[1],
            ),
            "filter_query": filter_parameters.urlencode(),
        },
    )