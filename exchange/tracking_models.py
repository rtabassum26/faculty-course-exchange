"""Decision, history, and AI records for exchange requests."""

from django.conf import settings
from django.db import models


class Notification(models.Model):
    """A private in-app update for one participant."""

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="exchange_notifications",
    )
    request = models.ForeignKey(
        "exchange.ExchangeRequest", on_delete=models.PROTECT,
        related_name="notifications",
    )
    kind = models.CharField(max_length=30)
    message = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    @property
    def title(self):
        return {
            "APPROVED": "Exchange approved", "REJECTED": "Exchange rejected",
            "CONFLICTED": "Assignment conflict", "REQUEST_RECEIVED": "New exchange request",
            "PARTNER_ACCEPTED": "Partner accepted", "PARTNER_DECLINED": "Partner declined",
        }.get(self.kind, "Exchange update")

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [models.UniqueConstraint(
            fields=["recipient", "request", "kind"],
            name="unique_participant_request_notice",
        )]


class Decision(models.Model):
    """One final coordinator decision per request."""

    class Action(models.TextChoices):
        APPROVE = "APPROVE", "Approve"
        REJECT = "REJECT", "Reject"

    request = models.OneToOneField(
        "exchange.ExchangeRequest",
        on_delete=models.PROTECT,
        related_name="decision",
    )

    coordinator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="exchange_decisions",
    )

    action = models.CharField(
        max_length=10,
        choices=Action.choices,
    )

    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

        constraints = [
            models.CheckConstraint(
                condition=models.Q(action__in=["APPROVE", "REJECT"]),
                name="decision_valid_action",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(action="APPROVE")
                    | (
                        models.Q(action="REJECT")
                        & ~models.Q(reason__regex=r"^\s*$")
                    )
                ),
                name="rejection_requires_reason",
            ),
        ]

    def __str__(self):
        return f"Exchange #{self.request_id}: {self.action}"


class HistoryEvent(models.Model):
    """An attributable event in a request's lifecycle."""

    request = models.ForeignKey(
        "exchange.ExchangeRequest",
        on_delete=models.PROTECT,
        related_name="history",
    )

    # A missing actor represents a system-generated event.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="exchange_history_events",
        null=True,
        blank=True,
    )

    action = models.CharField(max_length=60)

    previous_state = models.CharField(max_length=20, blank=True)
    new_state = models.CharField(max_length=20, blank=True)

    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"Exchange #{self.request_id}: {self.action}"


class AIArtifact(models.Model):
    """A versioned AI attempt and its source context."""

    class Kind(models.TextChoices):
        EXTRACTION = "EXTRACTION", "Request extraction"
        SUMMARY = "SUMMARY", "Review summary"

    class Status(models.TextChoices):
        SUCCESS = "SUCCESS", "Validated output"
        FAILED = "FAILED", "Failed or invalid output"

    request = models.ForeignKey(
        "exchange.ExchangeRequest",
        on_delete=models.PROTECT,
        related_name="ai_artifacts",
    )

    kind = models.CharField(
        max_length=15,
        choices=Kind.choices,
    )

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
    )

    provider = models.CharField(max_length=100)
    model_version = models.CharField(max_length=150)
    prompt_version = models.CharField(max_length=100)

    is_stub = models.BooleanField(default=False)

    # Keep references and the exact context used for generation.
    source_ids = models.JSONField(default=list, blank=True)
    source_snapshot = models.JSONField(default=dict, blank=True)

    # Store validated output separately from failure information.
    candidate_content = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=["EXTRACTION", "SUMMARY"]),
                name="ai_artifact_valid_kind",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["SUCCESS", "FAILED"]),
                name="ai_artifact_valid_status",
            ),
        ]

    def __str__(self):
        return (
            f"Exchange #{self.request_id}: "
            f"{self.kind} ({self.status})"
        )
