"""Create reproducible synthetic accounts and teaching assignments."""

from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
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

SEMESTER = "Fall 2026"


class Command(BaseCommand):
    help = "Create synthetic demo users, courses, and assigned sections."

    def handle(self, *args, **options):
        User = get_user_model()

        usernames = [
            f"faculty{number:02d}"
            for number in range(1, 66)
        ]
        usernames.append("coordinator")

        existing_names = set(
            User.objects.filter(
                username__in=usernames,
            ).values_list("username", flat=True)
        )

        password = None

        if len(existing_names) < len(usernames):
            self.stdout.write(
                "Choose a shared password for NEW synthetic accounts."
            )
            self.stdout.write(
                "Use these accounts only for local demonstrations."
            )

            password = getpass("Demo password: ")
            confirmation = getpass("Confirm demo password: ")

            if password != confirmation:
                raise CommandError("Passwords did not match.")

            try:
                validate_password(password)
            except ValidationError as exc:
                raise CommandError(
                    " ".join(exc.messages)
                ) from exc

        counts = {
            "users": 0,
            "courses": 0,
            "sections": 0,
        }

        with transaction.atomic():
            faculty_group, _ = Group.objects.get_or_create(
                name="Faculty",
            )
            coordinator_group, _ = Group.objects.get_or_create(
                name="Coordinator",
            )

            review_permission = Permission.objects.get(
                content_type__app_label="exchange",
                content_type__model="exchangerequest",
                codename="review_exchange",
            )
            coordinator_group.permissions.add(review_permission)

            faculty_users = []

            for number in range(1, 66):
                username = f"faculty{number:02d}"

                user, created = self.get_demo_user(
                    User=User,
                    username=username,
                    first_name="Faculty",
                    last_name=f"{number:02d}",
                    password=password,
                )

                user.groups.add(faculty_group)
                faculty_users.append(user)
                counts["users"] += int(created)

            coordinator, created = self.get_demo_user(
                User=User,
                username="coordinator",
                first_name="Demo",
                last_name="Coordinator",
                password=password,
            )

            coordinator.groups.add(coordinator_group)
            counts["users"] += int(created)

            courses = []

            for code, title in COURSES:
                course, created = Course.objects.get_or_create(
                    code=code,
                    defaults={"title": title},
                )

                courses.append(course)
                counts["courses"] += int(created)

            for index, faculty in enumerate(faculty_users):
                course = courses[index % len(courses)]
                section_number = str(index // len(courses) + 1)

                section_id = (
                    f"{course.code}-F2026-{section_number}"
                )

                section, created = (
                    CourseSection.objects.get_or_create(
                        section_id=section_id,
                        defaults={
                            "course": course,
                            "section_number": section_number,
                            "semester": SEMESTER,
                            "assigned_faculty": faculty,
                            "assignment_version": 1,
                        },
                    )
                )

                # Existing assignment owners are deliberately preserved.
                if (
                    section.course_id != course.pk
                    or section.semester != SEMESTER
                    or section.section_number != section_number
                ):
                    raise CommandError(
                        f"{section_id} conflicts with existing section data."
                    )

                counts["sections"] += int(created)

        self.stdout.write(self.style.SUCCESS(
            "Synthetic demo data is ready."
        ))

        self.stdout.write(
            f"New accounts: {counts['users']}"
        )
        self.stdout.write(
            f"New courses: {counts['courses']}"
        )
        self.stdout.write(
            f"New sections: {counts['sections']}"
        )

        self.stdout.write(
            "Faculty usernames: faculty01 through faculty65"
        )
        self.stdout.write(
            "Coordinator username: coordinator"
        )
        self.stdout.write(
            "Existing passwords and assignment owners were preserved."
        )

    @staticmethod
    def get_demo_user(
        *,
        User,
        username,
        first_name,
        last_name,
        password,
    ):
        """Create a demo account without replacing an existing account."""

        email = f"{username}@example.test"

        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                "email": email,
                "first_name": first_name,
                "last_name": last_name,
            },
        )

        if not created and user.email != email:
            raise CommandError(
                f"Username '{username}' belongs to a different account. "
                "No existing account was overwritten."
            )

        if created:
            if not password:
                raise CommandError(
                    "A password is required for new demo accounts."
                )

            user.set_password(password)
            user.save(update_fields=["password"])

        return user, created