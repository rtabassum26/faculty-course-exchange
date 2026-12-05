"""Participant notifications, committed with the workflow action."""

from exchange.models import Notification


def notify_participants(*, exchange, kind, message, recipients=None):
    recipient_ids = recipients if recipients is not None else {
        exchange.requester_id, exchange.partner_id,
    }
    for recipient_id in set(recipient_ids) - {None}:
        Notification.objects.get_or_create(
            recipient_id=recipient_id, request=exchange, kind=kind,
            defaults={"message": message},
        )
