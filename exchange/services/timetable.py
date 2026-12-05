"""Shared timetable checks for proposed faculty exchanges."""

from itertools import combinations

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.transaction import TransactionManagementError

from exchange.models import CourseSection


def lock_faculty_timetables(*faculty_ids):
    """Serialize assignment changes involving the same faculty.

    Call inside a transaction, before locking course-section rows.
    All assignment-changing services must use the same lock order.
    """

    if not connection.in_atomic_block:
        raise TransactionManagementError(
            "Timetable locks require an active transaction."
        )

    return list(
        get_user_model().objects.select_for_update(no_key=True)
        .filter(pk__in=set(faculty_ids))
        .order_by("pk")
    )


def has_complete_schedule(section):
    return (
        section.weekday is not None
        and section.start_time is not None
        and section.end_time is not None
    )


def sections_overlap(first, second):
    """Allow back-to-back classes, but reject overlapping intervals."""

    if not (
        has_complete_schedule(first)
        and has_complete_schedule(second)
    ):
        return False

    return (
        first.semester == second.semester
        and first.weekday == second.weekday
        and first.start_time < second.end_time
        and second.start_time < first.end_time
    )


def format_time(value):
    return value.strftime("%I:%M %p").lstrip("0")


def conflict_details(faculty, first, second):
    name = faculty.get_full_name() or faculty.username

    first_time = (
        f"{format_time(first.start_time)}–"
        f"{format_time(first.end_time)}"
    )
    second_time = (
        f"{format_time(second.start_time)}–"
        f"{format_time(second.end_time)}"
    )

    return {
        "faculty_id": faculty.pk,
        "faculty_name": name,
        "first_section": first.section_id,
        "second_section": second.section_id,
        "day": first.get_weekday_display(),
        "first_time": first_time,
        "second_time": second_time,
        "message": (
            f"{name}: {first.course.code} "
            f"({first.section_id}, {first_time}) overlaps with "
            f"{second.course.code} "
            f"({second.section_id}, {second_time}) "
            f"on {first.get_weekday_display()}."
        ),
    }


def overlapping_pairs(sections):
    return {
        tuple(sorted((first.pk, second.pk))): (first, second)
        for first, second in combinations(sections, 2)
        if sections_overlap(first, second)
    }


def check_exchange_timetable(
    *,
    requester,
    partner,
    offered_section,
    wanted_section,
):
    """Inspect both proposed timetables without changing assignments.

    For final approval, callers must first lock both faculty timetables
    and validate the current assignment owners and versions.
    """

    if offered_section.semester != wanted_section.semester:
        raise ValidationError(
            "Both sections must belong to the same semester."
        )

    if requester.pk == partner.pk:
        raise ValidationError(
            "An exchange requires two different faculty members."
        )

    semester = offered_section.semester

    current_sections = list(
        CourseSection.objects.filter(
            semester=semester,
            assigned_faculty_id__in=[requester.pk, partner.pk],
        )
        .select_related("course")
        .order_by("pk")
    )

    report = {
        "new_conflicts": [],
        "existing_conflicts": [],
        "missing_schedules": [],
        "blocking_issues": [],
    }

    proposed_exchanges = [
        (requester, offered_section, wanted_section),
        (partner, wanted_section, offered_section),
    ]

    for faculty, outgoing, incoming in proposed_exchanges:
        current = [
            section
            for section in current_sections
            if section.assigned_faculty_id == faculty.pk
        ]

        # Remove the outgoing class before adding the incoming class.
        proposed = [
            section
            for section in current
            if section.pk != outgoing.pk
        ]
        proposed.append(incoming)

        existing_pairs = overlapping_pairs(current)
        proposed_pairs = overlapping_pairs(proposed)

        for pair_id, pair in proposed_pairs.items():
            details = conflict_details(faculty, *pair)

            if pair_id in existing_pairs:
                report["existing_conflicts"].append(details)
            else:
                report["new_conflicts"].append(details)
                report["blocking_issues"].append(details["message"])

        for section in proposed:
            if not has_complete_schedule(section):
                name = faculty.get_full_name() or faculty.username

                message = (
                    f"Cannot verify {name}'s proposed timetable: "
                    f"{section.section_id} has no complete weekly schedule."
                )

                report["missing_schedules"].append({
                    "faculty_id": faculty.pk,
                    "faculty_name": name,
                    "section_id": section.section_id,
                    "message": message,
                })

                report["blocking_issues"].append(message)

    return report