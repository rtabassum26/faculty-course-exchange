"""Display and update the signed-in user's professional profile."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from exchange.models import UserProfile
from exchange.profile_forms import UserProfileForm


@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    """Allow users to edit only their own names and profile fields."""

    user_profile, _ = UserProfile.objects.get_or_create(
        user=request.user,
    )

    form = UserProfileForm(
        request.POST if request.method == "POST" else None,
        user=request.user,
        instance=user_profile,
    )

    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            request.user.first_name = form.cleaned_data["first_name"]
            request.user.last_name = form.cleaned_data["last_name"]

            request.user.save(
                update_fields=["first_name", "last_name"],
            )

            form.save()

        messages.success(request, "Your profile has been updated.")
        return redirect("exchange:profile")

    return render(
        request,
        "exchange/profile.html",
        {
            "form": form,
            "user_profile": user_profile,
        },
    )