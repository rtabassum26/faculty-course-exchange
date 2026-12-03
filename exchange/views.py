"""Browser views for faculty course exchanges."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from exchange.forms import RequestSubmissionForm
from exchange.models import ExchangeRequest
from exchange.permissions import require_coordinator, require_faculty
from exchange.services.lookup import own_sections
from exchange.services.requests import submit_request
from exchange.states import RequestStatus


@login_required
@require_GET
def dashboard(request):
    """Display only the records authorized for the signed-in user."""

    user = request.user

    if user.groups.filter(name="Coordinator").exists():
        require_coordinator(user)

        exchange_requests = ExchangeRequest.objects.select_related(
            "requester",
            "partner",
        )

        return render(
            request,
            "exchange/coordinator_dashboard.html",
            {
                "exchange_requests": exchange_requests,
                "pending_count": exchange_requests.filter(
                    status=RequestStatus.PENDING_REVIEW,
                ).count(),
            },
        )

    require_faculty(user)

    exchange_requests = (
        ExchangeRequest.objects.filter(
            Q(requester=user)
            | (
                Q(partner=user)
                & ~Q(status=RequestStatus.SUBMITTED)
            )
        )
        .select_related("requester", "partner")
    )

    return render(
        request,
        "exchange/index.html",
        {
            "sections": own_sections(requester=user),
            "exchange_requests": exchange_requests,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def request_create(request):
    """Preserve a faculty member's original request."""

    require_faculty(request.user)

    form = RequestSubmissionForm(
        request.POST if request.method == "POST" else None,
    )

    if request.method == "POST" and form.is_valid():
        exchange = submit_request(
            requester=request.user,
            original_text=form.cleaned_data["original_text"],
        )

        messages.success(
            request,
            f"Request #{exchange.pk} was saved. "
            "Its status is Submitted.",
        )

        return redirect("exchange:request_confirm", request_id=exchange.pk)

    return render(
        request,
        "exchange/request_form.html",
        {"form": form},
    )