"""Retrieve sections available for a faculty exchange."""

from django.core.exceptions import ValidationError

from exchange.models import CourseSection
from exchange.permissions import require_faculty


def own_sections(*, requester):
    """Return the requesting faculty member's current assignments."""

    require_faculty(requester)

    return CourseSection.objects.filter(
        assigned_faculty=requester,
    ).select_related("course")


def candidate_sections(
    *,
    requester,
    requester_section_id,
    desired_course_id,
):
    """Find assigned sections of the desired course in the same semester."""

    require_faculty(requester)

    offered_section = CourseSection.objects.filter(
        pk=requester_section_id,
        assigned_faculty=requester,
    ).first()

    if offered_section is None:
        raise ValidationError(
            "Select a section currently assigned to you."
        )

    return (
        CourseSection.objects.filter(
            course_id=desired_course_id,
            semester=offered_section.semester,
            assigned_faculty__is_active=True,
            assigned_faculty__groups__name="Faculty",
        )
        .exclude(assigned_faculty=requester)
        .select_related("course", "assigned_faculty")
        .order_by("section_id")
        .distinct()
    )