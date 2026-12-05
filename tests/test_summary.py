"""Offline tests for grounded summaries and coordinator integration."""

import json
from datetime import time
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse
from pydantic import ValidationError as SchemaValidationError

from exchange.ai.adapter import AIError
from exchange.ai.summary_schemas import ReviewSummary, validate_summary
from exchange.ai.summary_services import (
    generate_review_summary,
    read_review_sources,
    review_summary_context,
)
from exchange.models import AIArtifact, Course, CourseSection, Decision
from exchange.services.confirmation import confirm_request
from exchange.services.decisions import decide_request
from exchange.services.requests import cancel_request, submit_request
from exchange.services.responses import respond_to_request
from exchange.states import PartnerResponse, RequestStatus


class SummarySchemaTests(SimpleTestCase):
    def test_valid_source_reference_is_accepted(self):
        result = ReviewSummary.model_validate({
            "statements": [{
                "text": "The partner accepted.",
                "source_ids": ["consent:1"],
            }],
        })

        self.assertIs(
            validate_summary(
                result,
                {"consent:1": {"partner_response": "ACCEPTED"}},
            ),
            result,
        )

    def test_unknown_source_reference_is_rejected(self):
        result = ReviewSummary.model_validate({
            "statements": [{
                "text": "The partner accepted.",
                "source_ids": ["consent:999"],
            }],
        })

        with self.assertRaises(AIError):
            validate_summary(result, {"consent:1": {}})

    def test_whitespace_statement_is_rejected(self):
        result = ReviewSummary.model_validate({
            "statements": [{
                "text": "   ",
                "source_ids": ["request:1"],
            }],
        })

        with self.assertRaises(AIError):
            validate_summary(result, {"request:1": {}})

    def test_empty_statement_list_is_rejected(self):
        with self.assertRaises(SchemaValidationError):
            ReviewSummary.model_validate({"statements": []})


class SummaryIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        faculty_group = Group.objects.create(name="Faculty")
        coordinator_group = Group.objects.create(name="Coordinator")
        coordinator_group.permissions.add(
            Permission.objects.get(
                content_type__app_label="exchange",
                content_type__model="exchangerequest",
                codename="review_exchange",
            )
        )

        cls.requester = User.objects.create_user(username="requester")
        cls.partner = User.objects.create_user(username="partner")
        cls.coordinator = User.objects.create_user(username="coordinator")

        cls.requester.groups.add(faculty_group)
        cls.partner.groups.add(faculty_group)
        cls.coordinator.groups.add(coordinator_group)

        current_course = Course.objects.create(
            code="CSE101",
            title="Programming",
        )
        cls.desired_course = Course.objects.create(
            code="CSE102",
            title="Object-Oriented Programming",
        )

        cls.offered = CourseSection.objects.create(
            section_id="CSE101-F2026-1",
            course=current_course,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=cls.requester,
            weekday=0,
            start_time=time(9),
            end_time=time(10, 30),
        )
        cls.wanted = CourseSection.objects.create(
            section_id="CSE102-F2026-1",
            course=cls.desired_course,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=cls.partner,
            weekday=1,
            start_time=time(11),
            end_time=time(12, 30),
        )

    def setUp(self):
        self.exchange = self.make_exchange()

        self.adapter = Mock()
        self.adapter.provider = "test"
        self.adapter.model_version = "test-summary-model"
        self.adapter.is_stub = True
        self.adapter.generate.return_value = self.make_summary()

        # These tests never send real API requests.
        provider_patch = patch(
            "exchange.ai.summary_services.GeminiAdapter",
            return_value=self.adapter,
        )
        self.provider_factory = provider_patch.start()
        self.addCleanup(provider_patch.stop)

        self.client.force_login(self.coordinator)

    def make_exchange(self, accept=True):
        exchange = submit_request(
            requester=self.requester,
            original_text=(
                "I teach CSE101 and want CSE102 because "
                "it matches my teaching interests."
            ),
        )

        exchange = confirm_request(
            requester=self.requester,
            request_id=exchange.pk,
            requester_section_id=self.offered.pk,
            partner_section_id=self.wanted.pk,
            desired_course_id=self.desired_course.pk,
            reason="It matches my teaching interests.",
        )

        if accept:
            exchange = respond_to_request(
                partner=self.partner,
                request_id=exchange.pk,
                response=PartnerResponse.ACCEPTED,
            )

        return exchange

    def make_summary(self):
        return ReviewSummary.model_validate({
            "statements": [
                {
                    "text": "Requester requested CSE102 for CSE101.",
                    "source_ids": [f"request:{self.exchange.pk}"],
                },
                {
                    "text": "The partner accepted the proposed exchange.",
                    "source_ids": [f"consent:{self.exchange.pk}"],
                },
                {
                    "text": (
                        "CSE101-F2026-1 is currently assigned to requester."
                    ),
                    "source_ids": [f"section:{self.offered.pk}"],
                },
            ],
        })

    def add_section(self, *, weekday, start_time, end_time):
        course = Course.objects.create(
            code="CSE103",
            title="Data Structures",
        )

        return CourseSection.objects.create(
            section_id="CSE103-F2026-1",
            course=course,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=self.requester,
            weekday=weekday,
            start_time=start_time,
            end_time=end_time,
        )

    def generate(self):
        return generate_review_summary(
            coordinator=self.coordinator,
            request_id=self.exchange.pk,
        )

    def context(self):
        return review_summary_context(
            coordinator=self.coordinator,
            request_id=self.exchange.pk,
        )

    def url(self, name):
        return reverse(
            f"exchange:{name}",
            args=[self.exchange.pk],
        )

    def test_retrieval_excludes_unrelated_requests(self):
        submit_request(
            requester=self.partner,
            original_text="PRIVATE UNRELATED REQUEST",
        )

        sources = read_review_sources(
            coordinator=self.coordinator,
            request_id=self.exchange.pk,
        )

        self.assertEqual(
            set(sources),
            {
                f"request:{self.exchange.pk}",
                f"consent:{self.exchange.pk}",
                f"section:{self.offered.pk}",
                f"section:{self.wanted.pk}",
                f"timetable:{self.exchange.pk}",
            },
        )
        self.assertNotIn(
            "PRIVATE UNRELATED REQUEST",
            json.dumps(sources),
        )

    def test_success_stores_sources_without_deciding_or_swapping(self):
        artifact = self.generate()

        self.exchange.refresh_from_db()
        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

        self.assertEqual(artifact.status, AIArtifact.Status.SUCCESS)
        self.assertTrue(artifact.is_stub)
        self.assertEqual(artifact.prompt_version, "summary-v2")
        self.assertEqual(
            self.exchange.status,
            RequestStatus.PENDING_REVIEW,
        )
        self.assertEqual(
            self.offered.assigned_faculty_id,
            self.requester.pk,
        )
        self.assertEqual(
            self.wanted.assigned_faculty_id,
            self.partner.pk,
        )
        self.assertFalse(Decision.objects.exists())
        self.assertEqual(
            self.exchange.history.latest("pk").action,
            "AI_SUMMARY_SUCCEEDED",
        )

        payload = self.adapter.generate.call_args.kwargs["payload"]
        self.assertEqual(payload["sources"], artifact.source_snapshot)

    def test_ai_failure_does_not_prevent_human_approval(self):
        self.adapter.generate.side_effect = AIError("Service unavailable.")

        artifact = self.generate()

        self.assertEqual(artifact.status, AIArtifact.Status.FAILED)

        result = decide_request(
            coordinator=self.coordinator,
            request_id=self.exchange.pk,
            action=Decision.Action.APPROVE,
        )

        self.assertEqual(result.status, RequestStatus.APPROVED)

    def test_unknown_citation_marks_generation_failed(self):
        result = self.make_summary()
        result.statements[0].source_ids = ["request:999999"]
        self.adapter.generate.return_value = result

        artifact = self.generate()

        self.assertEqual(artifact.status, AIArtifact.Status.FAILED)
        self.assertEqual(self.context()["summary_statements"], [])

    def test_faculty_cannot_generate_before_provider_call(self):
        with self.assertRaises(PermissionDenied):
            generate_review_summary(
                coordinator=self.requester,
                request_id=self.exchange.pk,
            )

        self.adapter.generate.assert_not_called()

    def test_partner_acceptance_is_required_for_generation(self):
        cancel_request(
            requester=self.requester,
            request_id=self.exchange.pk,
        )
        awaiting = self.make_exchange(accept=False)

        # Awaiting requests are outside coordinator review access.
        with self.assertRaises(PermissionDenied):
            generate_review_summary(
                coordinator=self.coordinator,
                request_id=awaiting.pk,
            )

        self.adapter.generate.assert_not_called()

    def test_source_change_during_generation_rejects_output(self):
        def change_assignment_version(**kwargs):
            CourseSection.objects.filter(pk=self.offered.pk).update(
                assignment_version=2,
            )
            return self.make_summary()

        self.adapter.generate.side_effect = change_assignment_version

        artifact = self.generate()

        self.assertEqual(artifact.status, AIArtifact.Status.FAILED)
        self.assertIn("changed", artifact.error_message)
        self.assertEqual(self.context()["summary_statements"], [])

    def test_existing_summary_is_hidden_after_source_change(self):
        self.generate()

        CourseSection.objects.filter(pk=self.offered.pk).update(
            assignment_version=2,
        )

        context = self.context()

        self.assertTrue(context["summary_stale"])
        self.assertEqual(context["summary_statements"], [])

    def test_summary_is_stale_after_approval(self):
        self.generate()

        decide_request(
            coordinator=self.coordinator,
            request_id=self.exchange.pk,
            action=Decision.Action.APPROVE,
        )

        context = self.context()

        self.assertTrue(context["summary_stale"])
        self.assertEqual(context["summary_statements"], [])

    def test_failed_retry_preserves_previous_current_summary(self):
        first = self.generate()

        self.adapter.generate.side_effect = AIError("Service unavailable.")
        second = self.generate()

        context = self.context()

        self.assertEqual(second.status, AIArtifact.Status.FAILED)
        self.assertEqual(context["summary_artifact"].pk, first.pk)
        self.assertFalse(context["summary_stale"])
        self.assertEqual(len(context["summary_statements"]), 3)

    def test_opening_review_does_not_call_ai(self):
        response = self.client.get(self.url("request_review"))

        self.assertEqual(response.status_code, 200)
        self.provider_factory.assert_not_called()
        self.adapter.generate.assert_not_called()

    def test_browser_generation_displays_clickable_sources(self):
        response = self.client.post(
            self.url("request_summary"),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'href="#request:{self.exchange.pk}"',
        )
        self.assertContains(response, "AI-generated summary")
        self.assertContains(response, "test-summary-model")

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.PENDING_REVIEW,
        )

    def test_faculty_cannot_use_summary_endpoint(self):
        self.client.force_login(self.requester)

        response = self.client.post(self.url("request_summary"))

        self.assertEqual(response.status_code, 403)
        self.adapter.generate.assert_not_called()

    def test_get_cannot_trigger_generation(self):
        response = self.client.get(self.url("request_summary"))

        self.assertEqual(response.status_code, 405)
        self.adapter.generate.assert_not_called()

    def test_generation_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.coordinator)

        response = client.post(self.url("request_summary"))

        self.assertEqual(response.status_code, 403)
        self.adapter.generate.assert_not_called()

    def test_browser_failure_keeps_original_records_visible(self):
        self.adapter.generate.side_effect = AIError("Service unavailable.")

        response = self.client.post(
            self.url("request_summary"),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.exchange.original_text)
        self.assertContains(response, "Service unavailable.")
        self.assertTrue(response.context["can_decide"])
        self.assertTrue(response.context["can_approve"])
        self.assertFalse(Decision.objects.exists())

    def test_ai_receives_verified_timetable_results(self):
        self.add_section(
            weekday=1,
            start_time=time(12),
            end_time=time(13),
        )

        artifact = self.generate()

        payload = self.adapter.generate.call_args.kwargs["payload"]
        report = payload["sources"][f"timetable:{self.exchange.pk}"]

        self.assertEqual(artifact.status, AIArtifact.Status.SUCCESS)
        self.assertTrue(report["blocking_issues"])
        self.assertTrue(report["new_conflicts"])
        self.assertEqual(len(report["current_sections"]), 3)

    def test_other_teaching_section_change_invalidates_summary(self):
        additional = self.add_section(
            weekday=2,
            start_time=time(9),
            end_time=time(10, 30),
        )
        self.generate()

        self.assertFalse(self.context()["summary_stale"])

        CourseSection.objects.filter(pk=additional.pk).update(
            weekday=3,
        )

        context = self.context()

        self.assertTrue(context["summary_stale"])
        self.assertEqual(context["summary_statements"], [])

    def test_ai_claim_of_safety_cannot_override_timetable_protection(self):
        self.add_section(
            weekday=1,
            start_time=time(12),
            end_time=time(13),
        )

        # A valid citation does not guarantee a factually correct statement.
        self.adapter.generate.return_value = ReviewSummary.model_validate({
            "statements": [{
                "text": "The proposed exchange has no timetable conflicts.",
                "source_ids": [f"timetable:{self.exchange.pk}"],
            }],
        })

        self.generate()

        with self.assertRaises(ValidationError):
            decide_request(
                coordinator=self.coordinator,
                request_id=self.exchange.pk,
                action=Decision.Action.APPROVE,
            )

        self.exchange.refresh_from_db()
        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

        self.assertEqual(
            self.exchange.status,
            RequestStatus.PENDING_REVIEW,
        )
        self.assertFalse(Decision.objects.exists())
        self.assertEqual(
            self.offered.assigned_faculty_id,
            self.requester.pk,
        )
        self.assertEqual(
            self.wanted.assigned_faculty_id,
            self.partner.pk,
        )