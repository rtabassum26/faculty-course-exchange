"""Additional profile information for faculty and coordinators."""

from django.conf import settings
from django.db import models


class UserProfile(models.Model):
    """Optional professional information linked to a user account."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )

    department = models.CharField(
        max_length=150,
        blank=True,
    )

    position = models.CharField(
        max_length=150,
        blank=True,
    )

    joining_date = models.DateField(
        null=True,
        blank=True,
        help_text="Date you joined the institution.",
    )

    bio = models.TextField(
        max_length=2000,
        blank=True,
    )

    research_interests = models.TextField(
        max_length=1000,
        blank=True,
    )

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        name = self.user.get_full_name() or self.user.username
        return f"{name}'s profile"