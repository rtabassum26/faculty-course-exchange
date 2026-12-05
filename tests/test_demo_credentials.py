"""Demo upgrades preserve records and provide distinct private credentials."""

import csv
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from exchange.models import CourseSection


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DemoCredentialTests(TestCase):
    def test_seed_has_six_distinct_scheduled_courses_and_unique_passwords(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "credentials.csv"
            call_command("seed_demo", credentials_file=str(output), stdout=StringIO())
            with output.open(newline="", encoding="utf-8") as handle:
                passwords = {row["username"]: row["password"] for row in csv.DictReader(handle)}
            self.assertEqual(len(passwords), 66)
            self.assertEqual(len(set(passwords.values())), 66)
            User = get_user_model()
            for user in User.objects.filter(groups__name="Faculty"):
                self.assertGreaterEqual(user.teaching_sections.values("course_id").distinct().count(), 6)
                self.assertFalse(user.teaching_sections.filter(weekday=None).exists())
                self.assertTrue(user.check_password(passwords[user.username]))
            coordinator = User.objects.get(username="coordinator")
            self.assertTrue(coordinator.check_password(passwords["coordinator"]))
            self.assertFalse(coordinator.check_password(passwords["faculty01"]))
            original_password = User.objects.get(username="faculty01").password
            section = CourseSection.objects.filter(assigned_faculty__username="faculty01").first()
            replacement_owner = User.objects.get(username="faculty02")
            section.assigned_faculty = replacement_owner
            section.assignment_version = 2
            section.save(update_fields=["assigned_faculty", "assignment_version"])
            call_command("seed_demo", credentials_file=str(output), stdout=StringIO())
            section.refresh_from_db()
            self.assertEqual(section.assigned_faculty_id, replacement_owner.pk)
            self.assertEqual(section.assignment_version, 2)
            self.assertEqual(User.objects.get(username="faculty01").password, original_password)
            call_command("seed_demo", rotate_passwords=True, credentials_file=str(output), stdout=StringIO())
            with output.open(newline="", encoding="utf-8") as handle:
                rotated = {row["username"]: row["password"] for row in csv.DictReader(handle)}
            self.assertNotEqual(rotated["faculty01"], passwords["faculty01"])
            self.assertTrue(User.objects.get(username="faculty01").check_password(rotated["faculty01"]))

    def test_authenticated_user_can_change_only_their_own_password(self):
        User = get_user_model()
        user = User.objects.create_user(username="faculty", password="old-local-pass")
        other = User.objects.create_user(username="coordinator", password="other-local-pass")
        self.client.force_login(user)
        response = self.client.post(reverse("password_change"), {
            "old_password": "old-local-pass", "new_password1": "New-scheduled-course-26!",
            "new_password2": "New-scheduled-course-26!",
        })
        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        other.refresh_from_db()
        self.assertTrue(user.check_password("New-scheduled-course-26!"))
        self.assertTrue(other.check_password("other-local-pass"))
