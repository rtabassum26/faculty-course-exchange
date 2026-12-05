"""Role-aware navigation and private unread notification counts."""


def navigation(request):
    user = request.user
    if not user.is_authenticated:
        return {}
    groups = set(user.groups.values_list("name", flat=True))
    return {
        "nav_faculty": user.is_active and "Faculty" in groups,
        "nav_coordinator": user.is_active and "Coordinator" in groups
            and user.has_perm("exchange.review_exchange"),
        "unread_notifications": user.exchange_notifications.filter(read_at__isnull=True).count(),
    }
