"""Remove all exchange requests and their associated records."""

from django.core.management.base import BaseCommand
from django.db import transaction

from exchange.models import (
    AIArtifact,
    Decision,
    ExchangeRequest,
    HistoryEvent,
    Notification,
)


class Command(BaseCommand):
    help = (
        "Delete all exchange requests, decisions, AI artifacts, "
        "history, and notifications. Preserve users and assignments."
    )

    def handle(self, *args, **options):
        with transaction.atomic():
            request_count = ExchangeRequest.objects.count()

            # Remove dependent records before their protected requests.
            Notification.objects.all().delete()
            AIArtifact.objects.all().delete()
            Decision.objects.all().delete()
            HistoryEvent.objects.all().delete()
            ExchangeRequest.objects.all().delete()

        self.stdout.write(
            self.style.SUCCESS(
                f"Deleted {request_count} exchange requests "
                "and their associated records."
            )
        )

        self.stdout.write(
            "Accounts, profiles, passwords, courses, schedules, "
            "and current assignments were preserved."
        )