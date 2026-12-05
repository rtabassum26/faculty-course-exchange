"""Database models for faculty course exchanges."""

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from .states import PartnerResponse, RequestStatus


class Course(models.Model):
    """A course that may have multiple teaching sections."""

    code = models.CharField(max_length=20, unique=True)
    title = models.CharField(max_length=200)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} — {self.title}"


class CourseSection(models.Model):
    """One assigned section of a course in a particular semester."""

    section_id = models.CharField(max_length=60, unique=True)

    course = models.ForeignKey(
        Course,
        on_delete=models.PROTECT,
        related_name="sections",
    )

    section_number = models.CharField(max_length=10)
    semester = models.CharField(max_length=30)
    weekday = models.IntegerField(
        choices=[(0, "Monday"), (1, "Tuesday"), (2, "Wednesday"),
                 (3, "Thursday"), (4, "Friday"), (5, "Saturday"),
                 (6, "Sunday")],
        null=True, blank=True,
    )
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)

    assigned_faculty = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="teaching_sections",
    )

    assignment_version = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
    )

    class Meta:
        ordering = ["semester", "course__code", "section_number"]

        constraints = [
            models.UniqueConstraint(
                fields=["course", "semester", "section_number"],
                name="unique_course_section_per_semester",
            ),
            models.CheckConstraint(
                condition=models.Q(assignment_version__gte=1),
                name="section_assignment_version_positive",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(weekday__isnull=True, start_time__isnull=True, end_time__isnull=True)
                    | (models.Q(weekday__isnull=False, weekday__gte=0, weekday__lte=6,
                                start_time__isnull=False, end_time__isnull=False)
                       & models.Q(end_time__gt=models.F("start_time")))
                ),
                name="section_valid_schedule",
            ),
        ]

    def __str__(self):
        return (
            f"{self.course.code} / Section {self.section_number}"
            f" / {self.semester}"
        )


class ExchangeRequest(models.Model):
    """A request to exchange two assigned sections."""

    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submitted_exchanges",
    )

    original_text = models.TextField()

    # Candidate AI output stays separate from human-confirmed values.
    extracted_fields = models.JSONField(default=dict, blank=True)
    draft_fields = models.JSONField(default=dict, blank=True)
    confirmed_fields = models.JSONField(default=dict, blank=True)

    # These fields remain empty until the requester selects an exchange.
    desired_course = models.ForeignKey(
        Course,
        on_delete=models.PROTECT,
        related_name="exchange_requests",
        null=True,
        blank=True,
    )

    requester_section = models.ForeignKey(
        CourseSection,
        on_delete=models.PROTECT,
        related_name="outgoing_exchange_requests",
        null=True,
        blank=True,
    )

    partner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="received_exchanges",
        null=True,
        blank=True,
    )

    partner_section = models.ForeignKey(
        CourseSection,
        on_delete=models.PROTECT,
        related_name="incoming_exchange_requests",
        null=True,
        blank=True,
    )

    # Compare these snapshots with current versions during approval.
    expected_requester_version = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
    )

    expected_partner_version = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
    )

    status = models.CharField(
        max_length=20,
        choices=RequestStatus.choices,
        default=RequestStatus.SUBMITTED,
        db_index=True,
    )

    partner_response = models.CharField(
        max_length=10,
        choices=PartnerResponse.choices,
        default=PartnerResponse.WAITING,
    )

    confirmed_at = models.DateTimeField(null=True, blank=True)
    partner_responded_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

        permissions = [
            (
                "review_exchange",
                "Can review and decide faculty exchanges",
            ),
        ]

        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=RequestStatus.values),
                name="exchange_valid_status",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    partner_response__in=PartnerResponse.values,
                ),
                name="exchange_valid_partner_response",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(partner__isnull=True)
                    | ~models.Q(requester=models.F("partner"))
                ),
                name="exchange_different_faculty",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(requester_section__isnull=True)
                    | models.Q(partner_section__isnull=True)
                    | ~models.Q(
                        requester_section=models.F("partner_section"),
                    )
                ),
                name="exchange_different_sections",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(expected_requester_version__isnull=True)
                    | models.Q(expected_requester_version__gte=1)
                ),
                name="exchange_requester_version_positive",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(expected_partner_version__isnull=True)
                    | models.Q(expected_partner_version__gte=1)
                ),
                name="exchange_partner_version_positive",
            ),
        ]

    def __str__(self):
        return f"Exchange #{self.pk} — {self.get_status_display()}"

from .tracking_models import AIArtifact, Decision, HistoryEvent, Notification  # noqa: E402,F401
from .profile_models import UserProfile  # noqa: E402,F401
