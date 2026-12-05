"""Create synthetic faculty, schedules, and private demo credentials."""

import csv
import os
import secrets
import tempfile
from datetime import time
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from exchange.models import Course, CourseSection


COURSES = [
    ("CSE101", "Introduction to Programming"),
    ("CSE102", "Object-Oriented Programming"),
    ("CSE103", "Data Structures"),
    ("CSE104", "Algorithms"),
    ("CSE105", "Database Systems"),
    ("CSE106", "Operating Systems"),
    ("CSE107", "Computer Networks"),
    ("CSE108", "Software Engineering"),
    ("CSE109", "Artificial Intelligence"),
    ("CSE110", "Machine Learning"),
    ("CSE111", "Computer Architecture"),
    ("CSE112", "Discrete Mathematics"),
    ("CSE113", "Information Security"),
]

# These combinations are fictional names for synthetic accounts.
FIRST_NAMES = [
    "Ayesha",
    "Farhan",
    "Nusrat",
    "Arif",
    "Samira",
    "Rafiq",
    "Nadia",
    "Imran",
    "Farhana",
    "Tanvir",
    "Sadia",
    "Hasan",
    "Mehjabin",
]

LAST_NAMES = [
    "Rahman",
    "Ahmed",
    "Hassan",
    "Khan",
    "Chowdhury",
]

COORDINATOR_NAME = ("Mahmuda", "Islam")

SEMESTER = "Fall 2026"

SLOTS = [
    (day, time(hour), time(hour + 1, 30))
    for day in range(5)
    for hour in (9, 11, 14, 16)
]


def faculty_name(number):
    """Return a stable, unique name for each of the 65 faculty IDs."""

    group, index = divmod(number - 1, len(FIRST_NAMES))

    return (
        FIRST_NAMES[index],
        LAST_NAMES[(group + index) % len(LAST_NAMES)],
    )


class Command(BaseCommand):
    help = (
        "Seed named faculty with six scheduled courses each. "
        "Generate unique passwords for new demo accounts."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--rotate-passwords",
            action="store_true",
            help=(
                "Also replace existing synthetic account passwords "
                "with unique values."
            ),
        )

        parser.add_argument(
            "--credentials-file",
            default="demo_credentials.csv",
            help="Private local CSV destination; never commit this file.",
        )

    def handle(self, *args, **options):
        destination = Path(options["credentials_file"]).resolve()

        if not destination.parent.exists():
            raise CommandError(
                "The credentials file's parent directory must exist."
            )

        credentials = {}

        if destination.exists():
            with destination.open(
                newline="",
                encoding="utf-8",
            ) as handle:
                for row in csv.DictReader(handle):
                    if "username" not in row or "password" not in row:
                        raise CommandError(
                            "The existing credentials file has "
                            "an unexpected format."
                        )

                    credentials[row["username"]] = row["password"]

        changed = {}
        updated_names = 0

        counts = {
            "users": 0,
            "courses": 0,
            "sections": 0,
            "schedules": 0,
        }

        User = get_user_model()

        with transaction.atomic():
            faculty_group, _ = Group.objects.get_or_create(
                name="Faculty",
            )

            coordinator_group, _ = Group.objects.get_or_create(
                name="Coordinator",
            )

            coordinator_group.permissions.add(
                Permission.objects.get(
                    content_type__app_label="exchange",
                    content_type__model="exchangerequest",
                    codename="review_exchange",
                )
            )

            faculty = []

            for number in range(1, 67):
                is_faculty = number <= 65

                username = (
                    f"faculty{number:02d}"
                    if is_faculty
                    else "coordinator"
                )

                email = f"{username}@example.test"

                first_name, last_name = (
                    faculty_name(number)
                    if is_faculty
                    else COORDINATOR_NAME
                )

                user, created = User.objects.get_or_create(
                    username=username,
                    defaults={
                        "email": email,
                        "first_name": first_name,
                        "last_name": last_name,
                    },
                )

                if user.email != email:
                    raise CommandError(
                        f"{username} belongs to a different account; "
                        "no records were changed."
                    )

                old_placeholder = (
                    ("Faculty", f"{number:02d}")
                    if is_faculty
                    else ("Demo", "Coordinator")
                )

                current_name = (user.first_name, user.last_name)
                has_no_name = not user.get_full_name().strip()

                # Replace old demo labels but preserve customized names.
                if not created and (
                    current_name == old_placeholder or has_no_name
                ):
                    user.first_name = first_name
                    user.last_name = last_name
                    user.save(
                        update_fields=["first_name", "last_name"],
                    )
                    updated_names += 1

                if created or options["rotate_passwords"]:
                    password = secrets.token_urlsafe(18)

                    while password in changed.values():
                        password = secrets.token_urlsafe(18)

                    user.set_password(password)
                    user.save(update_fields=["password"])
                    changed[username] = password

                user.groups.add(
                    faculty_group if is_faculty else coordinator_group
                )

                if is_faculty:
                    faculty.append(user)

                counts["users"] += int(created)

            courses = []

            for code, title in COURSES:
                course, created = Course.objects.get_or_create(
                    code=code,
                    defaults={"title": title},
                )

                courses.append(course)
                counts["courses"] += int(created)

            # Retain original section IDs and existing assignment owners.
            for index, user in enumerate(faculty):
                course = courses[index % len(courses)]
                number = str(index // len(courses) + 1)

                section, created = CourseSection.objects.get_or_create(
                    section_id=f"{course.code}-F2026-{number}",
                    defaults={
                        "course": course,
                        "section_number": number,
                        "semester": SEMESTER,
                        "assigned_faculty": user,
                    },
                )

                if (
                    section.course_id != course.pk
                    or section.section_number != number
                    or section.semester != SEMESTER
                ):
                    raise CommandError(
                        f"Conflicting existing section: {section.section_id}"
                    )

                counts["sections"] += int(created)

            next_numbers = {}

            for course in courses:
                numbers = course.sections.filter(
                    semester=SEMESTER,
                ).values_list("section_number", flat=True)

                next_numbers[course.pk] = max(
                    [int(number) for number in numbers if number.isdigit()]
                    or [0]
                ) + 1

            for index, user in enumerate(faculty):
                assigned = user.teaching_sections.filter(
                    semester=SEMESTER,
                )

                owned_courses = set(
                    assigned.values_list("course_id", flat=True)
                )

                offset = index % len(courses)
                ordered_courses = courses[offset:] + courses[:offset]

                for course in ordered_courses:
                    if len(owned_courses) >= 6:
                        break

                    if course.pk in owned_courses:
                        continue

                    number = str(next_numbers[course.pk])
                    next_numbers[course.pk] += 1

                    CourseSection.objects.create(
                        section_id=f"{course.code}-F2026-{number}",
                        course=course,
                        section_number=number,
                        semester=SEMESTER,
                        assigned_faculty=user,
                    )

                    owned_courses.add(course.pk)
                    counts["sections"] += 1

                used = set(
                    assigned.exclude(weekday=None).values_list(
                        "weekday",
                        "start_time",
                        "end_time",
                    )
                )

                for section in assigned.filter(
                    weekday=None,
                ).order_by("pk"):
                    slot = next(
                        (slot for slot in SLOTS if slot not in used),
                        None,
                    )

                    if slot is None:
                        raise CommandError(
                            "No unused demo schedule slot remains "
                            f"for {user.username}."
                        )

                    section.weekday, section.start_time, section.end_time = slot

                    section.save(
                        update_fields=[
                            "weekday",
                            "start_time",
                            "end_time",
                        ],
                    )

                    used.add(slot)
                    counts["schedules"] += 1

        if changed:
            credentials.update(changed)

            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    newline="",
                    dir=destination.parent,
                    delete=False,
                ) as handle:
                    temporary = Path(handle.name)
                    os.chmod(temporary, 0o600)

                    writer = csv.DictWriter(
                        handle,
                        fieldnames=["username", "password"],
                    )
                    writer.writeheader()

                    for username, password in sorted(credentials.items()):
                        writer.writerow({
                            "username": username,
                            "password": password,
                        })

                os.replace(temporary, destination)

            except OSError as error:
                raise CommandError(
                    "Accounts were updated but credentials could not "
                    "be saved. Choose a writable destination and rerun "
                    "with --rotate-passwords."
                ) from error

        self.stdout.write(
            self.style.SUCCESS("Synthetic demo data is ready.")
        )

        for name, count in counts.items():
            self.stdout.write(f"New {name}: {count}")

        self.stdout.write(
            f"Updated placeholder display names: {updated_names}"
        )

        self.stdout.write(
            "Each seeded faculty has at least six distinct assigned "
            "courses with weekly schedules."
        )

        if changed:
            self.stdout.write(
                f"Unique passwords saved privately to: {destination}"
            )
            self.stdout.write(
                "Keep this file local. Existing sessions for rotated "
                "accounts will require a new login."
            )
        else:
            self.stdout.write(
                "Existing passwords and assignment owners were preserved."
            )