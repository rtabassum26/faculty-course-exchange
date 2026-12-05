"""Make previous coordinator outcomes visible without changing old requests."""
from django.db import migrations


def backfill_notifications(apps, schema_editor):
    Decision = apps.get_model("exchange", "Decision")
    Notification = apps.get_model("exchange", "Notification")
    for decision in Decision.objects.select_related("request").iterator():
        kind = {"APPROVE": "APPROVED", "REJECT": "REJECTED"}.get(decision.action)
        if not kind:
            continue
        exchange = decision.request
        message = f"Exchange #{exchange.pk} was {kind.lower()}."
        if decision.reason:
            message += f" Reason: {decision.reason[:180]}"
        for recipient_id in {exchange.requester_id, exchange.partner_id} - {None}:
            notice, created = Notification.objects.get_or_create(
                request_id=exchange.pk, recipient_id=recipient_id, kind=kind,
                defaults={"message": message},
            )
            if created:
                Notification.objects.filter(pk=notice.pk).update(created_at=decision.created_at)


class Migration(migrations.Migration):
    dependencies = [("exchange", "0004_notification_coursesection_end_time_and_more")]
    operations = [migrations.RunPython(backfill_notifications, migrations.RunPython.noop)]
