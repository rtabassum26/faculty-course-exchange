"""Browser views for request details and faculty workflow actions."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods
from django.views.decorators.http import require_POST

from exchange.forms import ExchangeConfirmationForm, PartnerLookupForm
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
@require_http_methods(["GET", "POST"])
def request_confirm(request, request_id):
    require_faculty(request.user)

    exchange = get_object_or_404(
        ExchangeRequest,
        pk=request_id,
        requester=request.user,
    )

    if exchange.status != RequestStatus.SUBMITTED:
        messages.error(request, "This request is already sent or closed.")
        return redirect("exchange:request_detail", request_id=exchange.pk)

    data = request.POST if request.method == "POST" else request.GET

    lookup_form = PartnerLookupForm(
        data or None,
        requester=request.user,
    )

    confirmation_form = None
    offered_section = None
    desired_course = None

    if lookup_form.is_bound and lookup_form.is_valid():
        offered_section = lookup_form.cleaned_data["requester_section"]
        desired_course = lookup_form.cleaned_data["desired_course"]

        confirmation_form = ExchangeConfirmationForm(
            request.POST if request.method == "POST" else None,
            requester=request.user,
            offered_section=offered_section,
            desired_course=desired_course,
        )

        if request.method == "POST" and confirmation_form.is_valid():
            try:
                confirm_request(
                    requester=request.user,
                    request_id=exchange.pk,
                    requester_section_id=offered_section.pk,
                    partner_section_id=(
                        confirmation_form.cleaned_data["partner_section"].pk
                    ),
                    desired_course_id=desired_course.pk,
                    reason=confirmation_form.cleaned_data["reason"],
                )
            except ValidationError as error:
                _show_validation_error(request, error)
            else:
                messages.success(request, "Exchange sent to your partner.")
                return redirect(
                    "exchange:request_detail",
                    request_id=exchange.pk,
                )

    return render(
        request,
        "exchange/confirm_request.html",
        {
            "exchange": exchange,
            "lookup_form": lookup_form,
            "confirmation_form": confirmation_form,
            "offered_section": offered_section,
            "desired_course": desired_course,
        },
    )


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