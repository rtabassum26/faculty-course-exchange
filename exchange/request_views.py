"""Request pages and faculty workflow actions."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from exchange.forms import ExtractionCorrectionForm, SendRequestForm
from exchange.models import Decision, ExchangeRequest
from exchange.permissions import require_faculty
from exchange.services.drafts import (
    correct_draft,
    resolve_draft,
    send_to_partner,
)
from exchange.services.requests import cancel_request
from exchange.services.responses import respond_to_request
from exchange.services.timetable import check_exchange_timetable
from exchange.states import ALLOWED_TRANSITIONS, RequestStatus
from exchange.views import visible_requests


def _visible_request(*, user, request_id):
    """Apply the same visibility rules to lists and direct URLs."""

    return get_object_or_404(
        visible_requests(user),
        pk=request_id,
    )


def _show_validation_error(request, error):
    for message in error.messages:
        messages.error(request, message)


def _blocked_timetable(message):
    """Use the standard report structure when verification is blocked."""

    return {
        "new_conflicts": [],
        "existing_conflicts": [],
        "missing_schedules": [],
        "blocking_issues": [message],
    }


def _candidate_rows(*, requester, resolved):
    """Preview each candidate without changing assignments."""

    offered = resolved["offered_section"]

    if offered is None or resolved["issues"] or resolved["active_request"]:
        return []

    rows = []

    for section in resolved["candidates"]:
        try:
            timetable = check_exchange_timetable(
                requester=requester,
                partner=section.assigned_faculty,
                offered_section=offered,
                wanted_section=section,
            )
        except ValidationError as error:
            timetable = _blocked_timetable(" ".join(error.messages))

        rows.append({
            "section": section,
            "timetable": timetable,
            "can_send": not timetable["blocking_issues"],
        })

    return rows


def _request_timetable(exchange):
    """Preview an active exchange using current assignments."""

    if exchange.status not in {
        RequestStatus.AWAITING_PARTNER,
        RequestStatus.PENDING_REVIEW,
    }:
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
        offered.pk == wanted.pk
        or exchange.requester_id == exchange.partner_id
        or offered.assigned_faculty_id != exchange.requester_id
        or wanted.assigned_faculty_id != exchange.partner_id
        or offered.assignment_version != exchange.expected_requester_version
        or wanted.assignment_version != exchange.expected_partner_version
        or offered.semester != wanted.semester
        or wanted.course_id != exchange.desired_course_id
    ):
        return _blocked_timetable(
            "Assignments changed after this request was sent. "
            "The requester should cancel and create a new request."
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


@login_required
@require_GET
def request_detail(request, request_id):
    exchange = _visible_request(
        user=request.user,
        request_id=request_id,
    )

    if request.user.groups.filter(name="Coordinator").exists():
        return redirect(
            "exchange:request_review",
            request_id=exchange.pk,
        )

    is_requester = exchange.requester_id == request.user.pk
    can_respond = (
        exchange.partner_id == request.user.pk
        and exchange.status == RequestStatus.AWAITING_PARTNER
    )

    timetable = _request_timetable(exchange)

    return render(
        request,
        "exchange/request_detail.html",
        {
            "exchange": exchange,
            "decision": Decision.objects.select_related(
                "coordinator",
            ).filter(request=exchange).first(),
            "timetable": timetable,
            "can_confirm": (
                is_requester
                and exchange.status == RequestStatus.SUBMITTED
            ),
            "can_respond": can_respond,
            "can_accept": (
                can_respond
                and timetable is not None
                and not timetable["blocking_issues"]
            ),
            "can_cancel": (
                is_requester
                and RequestStatus.CANCELLED
                in ALLOWED_TRANSITIONS.get(
                    exchange.status,
                    frozenset(),
                )
            ),
        },
    )


@login_required
@require_GET
def request_confirm(request, request_id):
    require_faculty(request.user)

    exchange = get_object_or_404(
        ExchangeRequest,
        pk=request_id,
        requester=request.user,
    )

    if exchange.status != RequestStatus.SUBMITTED:
        return redirect(
            "exchange:request_detail",
            request_id=exchange.pk,
        )

    resolved = resolve_draft(
        requester=request.user,
        exchange=exchange,
    )

    initial = dict(resolved["values"])
    initial["requester_section"] = initial.pop(
        "requester_section_id",
        None,
    )

    return render(
        request,
        "exchange/confirm_request.html",
        {
            "exchange": exchange,
            **resolved,
            "candidate_rows": _candidate_rows(
                requester=request.user,
                resolved=resolved,
            ),
            "correction_form": ExtractionCorrectionForm(
                requester=request.user,
                initial=initial,
            ),
        },
    )


@login_required
@require_POST
def request_correct(request, request_id):
    require_faculty(request.user)

    exchange = get_object_or_404(
        ExchangeRequest,
        pk=request_id,
        requester=request.user,
    )

    form = ExtractionCorrectionForm(
        request.POST,
        requester=request.user,
    )

    if form.is_valid():
        values = {
            key: form.cleaned_data[key]
            for key in ("current_course", "desired_course", "reason")
        }

        if form.cleaned_data.get("requester_section"):
            values["requester_section_id"] = (
                form.cleaned_data["requester_section"].pk
            )

        try:
            correct_draft(
                requester=request.user,
                request_id=exchange.pk,
                values=values,
            )
        except ValidationError as error:
            _show_validation_error(request, error)
        else:
            messages.success(
                request,
                "Corrections saved. Matching faculty have been refreshed.",
            )
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)

    return redirect(
        "exchange:request_confirm",
        request_id=exchange.pk,
    )


@login_required
@require_POST
def request_send(request, request_id):
    require_faculty(request.user)

    exchange = get_object_or_404(
        ExchangeRequest,
        pk=request_id,
        requester=request.user,
    )

    form = SendRequestForm(request.POST)

    if not form.is_valid():
        messages.error(request, "Select a valid partner section.")
        return redirect(
            "exchange:request_confirm",
            request_id=exchange.pk,
        )

    try:
        send_to_partner(
            requester=request.user,
            request_id=exchange.pk,
            partner_section_id=form.cleaned_data["partner_section_id"],
        )
    except ValidationError as error:
        _show_validation_error(request, error)
        return redirect(
            "exchange:request_confirm",
            request_id=exchange.pk,
        )

    messages.success(
        request,
        "Request sent to the selected faculty member.",
    )

    return redirect(
        "exchange:request_detail",
        request_id=exchange.pk,
    )


@login_required
@require_POST
def request_respond(request, request_id):
    require_faculty(request.user)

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

    return redirect(
        "exchange:request_detail",
        request_id=exchange.pk,
    )


@login_required
@require_POST
def request_cancel(request, request_id):
    require_faculty(request.user)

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

    return redirect(
        "exchange:request_detail",
        request_id=exchange.pk,
    )