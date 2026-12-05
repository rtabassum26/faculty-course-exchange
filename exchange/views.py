"""Dashboards, AI-led intake, and request/notification pages."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from exchange.ai.services import extract_request_fields
from exchange.forms import RequestSubmissionForm
from exchange.models import AIArtifact, ExchangeRequest, Notification
from exchange.permissions import require_coordinator, require_faculty
from exchange.services.lookup import own_sections
from exchange.services.requests import submit_request
from exchange.states import PartnerResponse, RequestStatus


COORDINATOR_VISIBLE_STATUSES = (
    RequestStatus.PENDING_REVIEW,
    RequestStatus.APPROVED,
    RequestStatus.REJECTED,
    RequestStatus.CONFLICTED,
    RequestStatus.CANCELLED,
)


def visible_requests(user):
    """Return only the requests this user's role permits them to see."""

    records = ExchangeRequest.objects.select_related(
        "requester",
        "partner",
        "requester_section__course",
        "partner_section__course",
    )

    if user.groups.filter(name="Coordinator").exists():
        require_coordinator(user)

        return records.filter(
            status__in=COORDINATOR_VISIBLE_STATUSES,
            partner_response=PartnerResponse.ACCEPTED,
            partner_responded_at__isnull=False,
            confirmed_at__isnull=False,
            partner__isnull=False,
            requester_section__isnull=False,
            partner_section__isnull=False,
        )

    require_faculty(user)

    return records.filter(
        Q(requester=user)
        | (
            Q(partner=user)
            & ~Q(status=RequestStatus.SUBMITTED)
        )
    )


@login_required
@require_GET
def dashboard(request):
    records = visible_requests(request.user)

    if request.user.groups.filter(name="Coordinator").exists():
        return render(
            request,
            "exchange/coordinator_dashboard.html",
            {
                "pending_count": records.filter(
                    status=RequestStatus.PENDING_REVIEW,
                ).count(),
                "total_count": records.count(),
                "approved_count": records.filter(
                    status=RequestStatus.APPROVED,
                ).count(),
            },
        )

    return render(
        request,
        "exchange/index.html",
        {
            "sections": own_sections(requester=request.user),
            "active_count": records.filter(
                status__in=[
                    RequestStatus.AWAITING_PARTNER,
                    RequestStatus.PENDING_REVIEW,
                ],
            ).count(),
            "incoming_count": records.filter(
                partner=request.user,
                status=RequestStatus.AWAITING_PARTNER,
            ).count(),
        },
    )


@login_required
@require_GET
def exchange_list(request):
    records = visible_requests(request.user)
    is_coordinator = request.user.groups.filter(
        name="Coordinator",
    ).exists()

    return render(
        request,
        "exchange/request_list.html",
        {
            "exchange_requests": records,
            "is_coordinator": is_coordinator,
            "outgoing": records.filter(requester=request.user),
            "incoming": records.filter(partner=request.user),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def request_create(request):
    require_faculty(request.user)

    form = RequestSubmissionForm(
        request.POST if request.method == "POST" else None,
    )

    if request.method == "POST" and form.is_valid():
        exchange = submit_request(
            requester=request.user,
            original_text=form.cleaned_data["original_text"],
        )

        artifact = extract_request_fields(
            requester=request.user,
            request_id=exchange.pk,
        )

        if artifact.status == AIArtifact.Status.SUCCESS:
            messages.success(
                request,
                "AI extracted your request. Review the details "
                "and choose a matching faculty member.",
            )
        else:
            messages.warning(
                request,
                "AI extraction was unavailable. Please clarify "
                "the fields below or retry extraction.",
            )

        return redirect(
            "exchange:request_confirm",
            request_id=exchange.pk,
        )

    return render(
        request,
        "exchange/request_form.html",
        {"form": form},
    )


@login_required
@require_GET
def notifications(request):
    visible_requests(request.user)

    return render(
        request,
        "exchange/notifications.html",
        {
            "notifications": Notification.objects.filter(
                recipient=request.user,
            ).select_related("request"),
        },
    )


@login_required
@require_POST
def notification_read(request, notification_id):
    records = visible_requests(request.user)

    notice = get_object_or_404(
        Notification,
        pk=notification_id,
        recipient=request.user,
    )

    # A notification must not bypass request visibility rules.
    exchange = get_object_or_404(
        records,
        pk=notice.request_id,
    )

    Notification.objects.filter(
        pk=notice.pk,
        recipient=request.user,
        read_at__isnull=True,
    ).update(read_at=timezone.now())

    route = (
        "exchange:request_review"
        if request.user.groups.filter(name="Coordinator").exists()
        else "exchange:request_detail"
    )

    return redirect(route, request_id=exchange.pk)


@login_required
@require_POST
def notifications_read_all(request):
    visible_requests(request.user)

    Notification.objects.filter(
        recipient=request.user,
        read_at__isnull=True,
    ).update(read_at=timezone.now())

    return redirect("exchange:notifications")