"""Browser routes for faculty course exchanges."""

from django.urls import path

from . import views


app_name = "exchange"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path(
        "requests/new/",
        views.request_create,
        name="request_create",
    ),
]