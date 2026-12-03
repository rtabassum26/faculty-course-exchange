"""Append attributable request-history events."""

from exchange.models import HistoryEvent


def record_event(
    *,
    request,
    actor,
    action,
    previous_state="",
    new_state="",
    details=None,
):
    """Call within the transaction that performs the recorded action."""

    return HistoryEvent.objects.create(
        request=request,
        actor=actor,
        action=action,
        previous_state=previous_state,
        new_state=new_state,
        details={} if details is None else details,
    )