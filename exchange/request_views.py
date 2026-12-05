"""Browser views for request details and faculty workflow actions."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods
from django.views.decorators.http import require_POST

from exchange.forms import ExtractionCorrectionForm, SendRequestForm
from exchange.services.drafts import correct_draft, draft_values, resolve_draft, send_to_partner
from exchange.models import Decision, ExchangeRequest
from exchange.permissions import require_coordinator, require_faculty
from exchange.services.confirmation import confirm_request
from exchange.services.requests import cancel_request
from exchange.services.responses import respond_to_request
from exchange.states import ALLOWED_TRANSITIONS, RequestStatus


def _visible_request(*, user, request_id):
    """Resolve a request without exposing another faculty's records."""

    queryset = ExchangeRequest.objects.select_related(
        "requester",
        "partner",
        "requester_section__course",
        "partner_section__course",
    )

    if user.groups.filter(name="Coordinator").exists():
        require_coordinator(user)
    else:
        require_faculty(user)
        queryset = queryset.filter(
            Q(requester=user)
            | (
                Q(partner=user)
                & ~Q(status=RequestStatus.SUBMITTED)
            )
        )

    return get_object_or_404(queryset, pk=request_id)


def _show_validation_error(request, error):
    for message in error.messages:
        messages.error(request, message)


@login_required
@require_GET
def request_detail(request, request_id):
    exchange = _visible_request(
        user=request.user,
        request_id=request_id,
    )

    is_requester = exchange.requester_id == request.user.pk

    return render(
        request,
        "exchange/request_detail.html",
        {
            "exchange": exchange,
            "history": exchange.history.select_related("actor"),
            "decision": Decision.objects.filter(request=exchange).first(),
            "can_confirm": (
                is_requester
                and exchange.status == RequestStatus.SUBMITTED
            ),
            "can_respond": (
                exchange.partner_id == request.user.pk
                and exchange.status == RequestStatus.AWAITING_PARTNER
            ),
            "can_cancel": (
                is_requester
                and RequestStatus.CANCELLED
                in ALLOWED_TRANSITIONS.get(exchange.status, frozenset())
            ),
        },
    )


@login_required
@require_GET
def request_confirm(request, request_id):
    require_faculty(request.user)
    exchange = get_object_or_404(ExchangeRequest, pk=request_id, requester=request.user)
    if exchange.status != RequestStatus.SUBMITTED:
        return redirect("exchange:request_detail", request_id=exchange.pk)
    resolved = resolve_draft(requester=request.user, exchange=exchange)
    initial = dict(resolved["values"])
    initial["requester_section"] = initial.pop("requester_section_id", None)
    return render(request, "exchange/confirm_request.html", {
        "exchange": exchange, **resolved,
        "correction_form": ExtractionCorrectionForm(requester=request.user, initial=initial),
    })


@login_required
@require_POST
def request_correct(request, request_id):
    require_faculty(request.user)
    exchange = get_object_or_404(ExchangeRequest, pk=request_id, requester=request.user)
    form = ExtractionCorrectionForm(request.POST, requester=request.user)
    if form.is_valid():
        values = {key: form.cleaned_data[key] for key in ("current_course", "desired_course", "reason")}
        if form.cleaned_data.get("requester_section"):
            values["requester_section_id"] = form.cleaned_data["requester_section"].pk
        try:
            correct_draft(requester=request.user, request_id=exchange.pk, values=values)
        except ValidationError as error:
            _show_validation_error(request, error)
        else:
            messages.success(request, "Corrections saved. Matching faculty have been refreshed.")
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
    return redirect("exchange:request_confirm", request_id=exchange.pk)


@login_required
@require_POST
def request_send(request, request_id):
    require_faculty(request.user)
    exchange = get_object_or_404(ExchangeRequest, pk=request_id, requester=request.user)
    form = SendRequestForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Select a valid partner section.")
        return redirect("exchange:request_confirm", request_id=exchange.pk)
    try:
        send_to_partner(requester=request.user, request_id=exchange.pk,
                        partner_section_id=form.cleaned_data["partner_section_id"])
    except ValidationError as error:
        _show_validation_error(request, error)
        return redirect("exchange:request_confirm", request_id=exchange.pk)
    messages.success(request, "Request sent to the selected faculty member.")
    return redirect("exchange:request_detail", request_id=exchange.pk)


@login_required
@require_POST
def request_respond(request, request_id):
    exchange = _visible_request(
        user=request.user,
        request_id=request_id,
    )

    try:
        respond_to_request(
            partner=request.user,
            request_id=exchange.pk,
            response=request.POST.get("response", ""),
        )
    except ValidationError as error:
        _show_validation_error(request, error)
    else:
        messages.success(request, "Your response was recorded.")

    return redirect("exchange:request_detail", request_id=exchange.pk)


@login_required
@require_POST
def request_cancel(request, request_id):
    exchange = _visible_request(
        user=request.user,
        request_id=request_id,
    )

    try:
        cancel_request(
            requester=request.user,
            request_id=exchange.pk,
        )
    except ValidationError as error:
        _show_validation_error(request, error)
    else:
        messages.success(request, "Request cancelled.")

    return redirect("exchange:request_detail", request_id=exchange.pk)