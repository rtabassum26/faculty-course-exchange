"""Browser tests for request submission."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse
from unittest.mock import patch
from exchange.ai.adapter import AIError

from exchange.models import ExchangeRequest
from exchange.states import RequestStatus


class SubmissionViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        faculty_group = Group.objects.create(name="Faculty")
        coordinator_group = Group.objects.create(name="Coordinator")

        cls.faculty = User.objects.create_user(username="faculty")
        cls.coordinator = User.objects.create_user(username="coordinator")

        cls.faculty.groups.add(faculty_group)
        cls.coordinator.groups.add(coordinator_group)

    def setUp(self):
        provider_patch = patch("exchange.ai.services.GeminiAdapter")
        self.provider = provider_patch.start()
        self.provider.return_value.provider = "test"
        self.provider.return_value.model_version = "test-model"
        self.provider.return_value.is_stub = True
        self.provider.return_value.generate.side_effect = AIError("Simulated unavailable provider")
        self.addCleanup(provider_patch.stop)

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(reverse("exchange:request_create"))

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))

    def test_submission_redirects_to_confirmation_and_preserves_original(self):
        self.client.force_login(self.faculty)
        original = "  Exchange CSE101 for CSE102, please.\n"

        response = self.client.post(
            reverse("exchange:request_create"),
            {"original_text": original},
        )

        exchange = ExchangeRequest.objects.get()

        self.assertRedirects(
            response,
            reverse(
                "exchange:request_confirm",
                args=[exchange.pk],
            ),
        )

        self.assertEqual(exchange.requester_id, self.faculty.pk)
        self.assertEqual(exchange.original_text, original)
        self.assertEqual(exchange.status, RequestStatus.SUBMITTED)
        self.assertEqual(exchange.history.count(), 2)

        dashboard = self.client.get(reverse("exchange:exchange_list"))
        self.assertContains(dashboard, f"#{exchange.pk}")

    def test_blank_submission_shows_error_without_creating_request(self):
        self.client.force_login(self.faculty)

        response = self.client.post(
            reverse("exchange:request_create"),
            {"original_text": "   "},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Please describe your exchange request.",
        )
        self.assertFalse(ExchangeRequest.objects.exists())

    def test_coordinator_without_faculty_role_cannot_submit(self):
        self.client.force_login(self.coordinator)

        response = self.client.post(
            reverse("exchange:request_create"),
            {"original_text": "Exchange my course."},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(ExchangeRequest.objects.exists())

    def test_submission_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.faculty)

        response = client.post(
            reverse("exchange:request_create"),
            {"original_text": "Exchange my course."},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(ExchangeRequest.objects.exists())