"""Server-side role checks."""

from django.core.exceptions import PermissionDenied


def require_faculty(user):
    """Allow only active users assigned to the Faculty group."""

    if (
        not user.is_authenticated
        or not user.is_active
        or not user.groups.filter(name="Faculty").exists()
    ):
        raise PermissionDenied("Faculty access is required.")


def require_coordinator(user):
    """Require both coordinator membership and review permission."""

    if (
        not user.is_authenticated
        or not user.is_active
        or not user.groups.filter(name="Coordinator").exists()
        or not user.has_perm("exchange.review_exchange")
    ):
        raise PermissionDenied("Coordinator access is required.")