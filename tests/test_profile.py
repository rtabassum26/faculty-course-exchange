"""Tests for private profile updates and account protection."""

from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase
from django.urls import reverse

from exchange.models import UserProfile


class ProfileTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        faculty_group = Group.objects.create(name="Faculty")
        coordinator_group = Group.objects.create(name="Coordinator")

        coordinator_group.permissions.add(
            Permission.objects.get(
                content_type__app_label="exchange",
                codename="review_exchange",
            )
        )

        cls.faculty = User.objects.create_user(
            username="faculty",
            first_name="Original",
            last_name="Name",
        )
        cls.other = User.objects.create_user(
            username="other",
            first_name="Other",
        )
        cls.coordinator = User.objects.create_user(
            username="coordinator",
        )

        cls.faculty.groups.add(faculty_group)
        cls.other.groups.add(faculty_group)
        cls.coordinator.groups.add(coordinator_group)

    def setUp(self):
        self.client.force_login(self.faculty)
        self.url = reverse("exchange:profile")

    def profile_data(self, **changes):
        data = {
            "first_name": "Updated",
            "last_name": "Faculty",
            "department": "Computer Science",
            "position": "Lecturer",
            "joining_date": "2024-08-01",
            "bio": "I teach programming and algorithms.",
            "research_interests": "Machine learning and software engineering.",
        }
        data.update(changes)
        return data

    def test_anonymous_user_is_redirected_to_login(self):
        self.client.logout()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))

    def test_opening_profile_creates_only_own_profile(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            UserProfile.objects.filter(user=self.faculty).exists()
        )
        self.assertFalse(
            UserProfile.objects.filter(user=self.other).exists()
        )

    def test_valid_update_saves_names_and_professional_fields(self):
        account_created = self.faculty.date_joined

        response = self.client.post(
            self.url,
            self.profile_data(),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)

        self.faculty.refresh_from_db()
        profile = UserProfile.objects.get(user=self.faculty)

        self.assertEqual(self.faculty.first_name, "Updated")
        self.assertEqual(self.faculty.last_name, "Faculty")
        self.assertEqual(self.faculty.date_joined, account_created)
        self.assertEqual(profile.department, "Computer Science")
        self.assertEqual(profile.position, "Lecturer")
        self.assertEqual(profile.joining_date, date(2024, 8, 1))
        self.assertEqual(
            profile.research_interests,
            "Machine learning and software engineering.",
        )
        self.assertContains(response, "Updated Faculty")

    def test_invalid_date_does_not_save_changes(self):
        response = self.client.post(
            self.url,
            self.profile_data(joining_date="not-a-date"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("joining_date", response.context["form"].errors)

        self.faculty.refresh_from_db()
        profile = UserProfile.objects.get(user=self.faculty)

        self.assertEqual(self.faculty.first_name, "Original")
        self.assertEqual(profile.department, "")

    def test_forged_account_fields_cannot_target_another_user(self):
        other_profile = UserProfile.objects.create(
            user=self.other,
            department="Original department",
        )

        data = self.profile_data()
        data.update({
            "user": self.other.pk,
            "id": other_profile.pk,
            "username": "hijacked",
            "is_staff": "true",
            "is_superuser": "true",
        })

        self.client.post(self.url, data)

        self.faculty.refresh_from_db()
        self.other.refresh_from_db()
        other_profile.refresh_from_db()

        self.assertEqual(self.faculty.username, "faculty")
        self.assertFalse(self.faculty.is_staff)
        self.assertFalse(self.faculty.is_superuser)
        self.assertEqual(self.other.first_name, "Other")
        self.assertEqual(other_profile.department, "Original department")
        self.assertEqual(
            UserProfile.objects.get(user=self.faculty).department,
            "Computer Science",
        )

    def test_profile_update_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.faculty)

        response = client.post(self.url, self.profile_data())

        self.assertEqual(response.status_code, 403)

    def test_coordinator_can_update_own_profile(self):
        self.client.force_login(self.coordinator)

        response = self.client.post(
            self.url,
            self.profile_data(position="Course Coordinator"),
        )

        self.assertRedirects(response, self.url)
        self.assertEqual(
            UserProfile.objects.get(user=self.coordinator).position,
            "Course Coordinator",
        )
        self.assertFalse(
            UserProfile.objects.filter(user=self.faculty).exists()
        )

    def test_profile_text_is_escaped_when_displayed(self):
        response = self.client.post(
            self.url,
            self.profile_data(bio="<script>alert('test')</script>"),
            follow=True,
        )

        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, "<script>alert('test')</script>")

    def test_username_and_account_creation_date_are_not_editable(self):
        response = self.client.get(self.url)

        self.assertNotContains(response, 'name="username"')
        self.assertNotContains(response, 'name="date_joined"')

    def test_unsupported_method_is_rejected(self):
        response = self.client.put(self.url)

        self.assertEqual(response.status_code, 405)