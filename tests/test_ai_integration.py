"""Offline tests for extraction persistence and browser integration."""

from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from exchange.ai.adapter import AIError
from exchange.ai.services import extract_request_fields
from exchange.models import AIArtifact
from exchange.services.requests import cancel_request, submit_request
from exchange.states import RequestStatus

from tests.test_ai import ORIGINAL_TEXT, make_result


class ExtractionIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        group = Group.objects.create(name="Faculty")

        cls.requester = User.objects.create_user(username="requester")
        cls.outsider = User.objects.create_user(username="outsider")

        cls.requester.groups.add(group)
        cls.outsider.groups.add(group)

    def setUp(self):
        self.exchange = submit_request(
            requester=self.requester,
            original_text=ORIGINAL_TEXT,
        )

        self.adapter = Mock()
        self.adapter.provider = "test"
        self.adapter.model_version = "test-model"
        self.adapter.is_stub = True
        self.adapter.generate.return_value = make_result()

    def extract(self, requester=None):
        return extract_request_fields(
            requester=self.requester if requester is None else requester,
            request_id=self.exchange.pk,
            adapter=self.adapter,
        )

    def url(self):
        return reverse(
            "exchange:request_extract",
            args=[self.exchange.pk],
        )

    def test_success_preserves_original_and_records_artifact(self):
        artifact = self.extract()
        self.exchange.refresh_from_db()

        self.assertEqual(artifact.status, AIArtifact.Status.SUCCESS)
        self.assertTrue(artifact.is_stub)
        self.assertEqual(
            artifact.source_snapshot["original_text"],
            ORIGINAL_TEXT,
        )
        self.assertEqual(
            self.exchange.extracted_fields["current_course"]["value"],
            "CSE101",
        )
        self.assertEqual(self.exchange.original_text, ORIGINAL_TEXT)
        self.assertEqual(self.exchange.status, RequestStatus.SUBMITTED)
        self.assertEqual(self.exchange.confirmed_fields, {})
        self.assertEqual(self.exchange.history.count(), 2)

    def test_provider_failure_records_attempt_and_keeps_manual_path(self):
        self.adapter.generate.side_effect = AIError("Service unavailable.")

        artifact = self.extract()
        self.exchange.refresh_from_db()

        self.assertEqual(artifact.status, AIArtifact.Status.FAILED)
        self.assertEqual(self.exchange.extracted_fields, {})
        self.assertEqual(self.exchange.status, RequestStatus.SUBMITTED)

        self.client.force_login(self.requester)
        response = self.client.get(
            reverse(
                "exchange:request_confirm",
                args=[self.exchange.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'action="{}"'.format(
            reverse("exchange:request_correct", args=[self.exchange.pk])
        ))

    def test_fabricated_quote_is_not_applied(self):
        result = make_result()
        result.current_course.source_quote = "CSE999"
        self.adapter.generate.return_value = result

        artifact = self.extract()
        self.exchange.refresh_from_db()

        self.assertEqual(artifact.status, AIArtifact.Status.FAILED)
        self.assertEqual(self.exchange.extracted_fields, {})

    def test_wrong_owner_is_denied_before_provider_call(self):
        with self.assertRaises(PermissionDenied):
            self.extract(requester=self.outsider)

        self.adapter.generate.assert_not_called()
        self.assertFalse(AIArtifact.objects.exists())

    def test_closed_request_is_denied_before_provider_call(self):
        cancel_request(
            requester=self.requester,
            request_id=self.exchange.pk,
        )

        with self.assertRaises(ValidationError):
            self.extract()

        self.adapter.generate.assert_not_called()

    def test_cancellation_during_generation_prevents_applying_output(self):
        def cancel_during_generation(**kwargs):
            cancel_request(
                requester=self.requester,
                request_id=self.exchange.pk,
            )
            return make_result()

        self.adapter.generate.side_effect = cancel_during_generation

        artifact = self.extract()
        self.exchange.refresh_from_db()

        self.assertEqual(artifact.status, AIArtifact.Status.FAILED)
        self.assertEqual(self.exchange.status, RequestStatus.CANCELLED)
        self.assertEqual(self.exchange.extracted_fields, {})

    def test_browser_extraction_displays_candidates(self):
        self.client.force_login(self.requester)

        with patch(
            "exchange.ai.services.GeminiAdapter",
            return_value=self.adapter,
        ):
            response = self.client.post(self.url(), follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "AI-extracted details")
        self.assertContains(response, "CSE101")
        self.assertContains(response, "it matches my interests.")

    def test_extraction_endpoint_requires_post_and_csrf(self):
        self.client.force_login(self.requester)

        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 405)

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.requester)

        response = client.post(self.url())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AIArtifact.objects.exists())