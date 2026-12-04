"""Browser routes for faculty course exchanges."""

from django.urls import path

from . import (
    ai_views,
    coordinator_views,
    request_views,
    summary_views,
    views,
)


app_name = "exchange"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path(
        "requests/new/",
        views.request_create,
        name="request_create",
    ),
    path(
        "requests/<int:request_id>/",
        request_views.request_detail,
        name="request_detail",
    ),
    path(
        "requests/<int:request_id>/extract/",
        ai_views.request_extract,
        name="request_extract",
    ),
    path(
        "requests/<int:request_id>/confirm/",
        request_views.request_confirm,
        name="request_confirm",
    ),
    path(
        "requests/<int:request_id>/respond/",
        request_views.request_respond,
        name="request_respond",
    ),
    path(
        "requests/<int:request_id>/cancel/",
        request_views.request_cancel,
        name="request_cancel",
    ),
    path(
        "requests/<int:request_id>/review/",
        coordinator_views.request_review,
        name="request_review",
    ),
    path(
        "requests/<int:request_id>/summary/",
        summary_views.request_summary,
        name="request_summary",
    ),
    path(
        "requests/<int:request_id>/decision/",
        coordinator_views.request_decide,
        name="request_decide",
    ),
]