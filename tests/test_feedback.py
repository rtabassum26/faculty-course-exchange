"""Regression checks for the requested AI-first workflow and navigation."""

from datetime import time
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from exchange.ai.schemas import ExtractionResult
from exchange.models import Course, CourseSection, ExchangeRequest, Notification
from exchange.services.confirmation import confirm_request
from exchange.services.decisions import decide_request
from exchange.services.drafts import correct_draft, resolve_draft, send_to_partner
from exchange.services.requests import cancel_request, submit_request
from exchange.services.responses import respond_to_request
from exchange.states import RequestStatus


class FeedbackWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        faculty = Group.objects.create(name="Faculty")
        coordinator = Group.objects.create(name="Coordinator")
        coordinator.permissions.add(Permission.objects.get(
            content_type__app_label="exchange", codename="review_exchange"))
        cls.owner = User.objects.create_user(username="owner")
        cls.partner = User.objects.create_user(username="partner")
        cls.other = User.objects.create_user(username="other")
        cls.coordinator = User.objects.create_user(username="coordinator")
        for user in (cls.owner, cls.partner, cls.other):
            user.groups.add(faculty)
        cls.coordinator.groups.add(coordinator)
        cls.current = Course.objects.create(code="CSE101", title="Programming")
        cls.desired = Course.objects.create(code="CSE102", title="Objects")
        cls.offered = CourseSection.objects.create(
            section_id="A", course=cls.current, section_number="1", semester="Fall 2026",
            assigned_faculty=cls.owner, weekday=0, start_time=time(9), end_time=time(10, 30))
        cls.wanted = CourseSection.objects.create(
            section_id="B", course=cls.desired, section_number="1", semester="Fall 2026",
            assigned_faculty=cls.partner, weekday=1, start_time=time(11), end_time=time(12, 30))
        cls.alternative = CourseSection.objects.create(
            section_id="C", course=cls.desired, section_number="2", semester="Fall 2026",
            assigned_faculty=cls.other, weekday=2, start_time=time(9), end_time=time(10, 30))

    def setUp(self):
        self.client.force_login(self.owner)
        self.exchange = self.draft()

    def draft(self):
        exchange = submit_request(requester=self.owner,
            original_text="I teach CSE101 and want CSE102 because I taught it before.")
        exchange.extracted_fields = {
            "current_course": {"value": "CSE101", "source_quote": "CSE101"},
            "desired_course": {"value": "CSE102", "source_quote": "CSE102"},
            "reason": {"value": "I taught it before", "source_quote": "I taught it before"},
        }
        exchange.save(update_fields=["extracted_fields"])
        return exchange

    def send(self, exchange=None, section=None):
        return send_to_partner(requester=self.owner,
            request_id=(exchange or self.exchange).pk,
            partner_section_id=(section or self.wanted).pk)

    def accept(self):
        self.send()
        return respond_to_request(partner=self.partner, request_id=self.exchange.pk, response="ACCEPTED")

    def test_submission_runs_ai_once_without_sending(self):
        adapter = Mock(provider="test", model_version="test-model", is_stub=True)
        adapter.generate.return_value = ExtractionResult.model_validate(self.exchange.extracted_fields)
        with patch("exchange.ai.services.GeminiAdapter", return_value=adapter):
            response = self.client.post(reverse("exchange:request_create"),
                {"original_text": self.exchange.original_text}, follow=True)
        created = ExchangeRequest.objects.latest("pk")
        self.assertEqual(response.status_code, 200)
        adapter.generate.assert_called_once()
        self.assertEqual(created.status, RequestStatus.SUBMITTED)
        self.assertIsNone(created.partner_id)
        self.assertEqual(created.extracted_fields["reason"]["value"], "I taught it before")

    def test_candidates_are_resolved_without_manual_lookup(self):
        response = self.client.get(reverse("exchange:request_confirm", args=[self.exchange.pk]))
        self.assertCountEqual(list(response.context["candidates"]), [self.wanted, self.alternative])
        self.assertContains(response, "Day and time")
        self.assertContains(response, "Tuesday")
        self.assertContains(response, "Send request")
        self.assertContains(response, '<dl class="extracted-details">')
        self.assertNotContains(response, "Find partners")
        self.assertNotContains(response, self.exchange.original_text)

    def test_send_uses_server_resolved_values_and_selects_one_partner(self):
        response = self.client.post(reverse("exchange:request_send", args=[self.exchange.pk]), {
            "partner_section_id": self.wanted.pk,
            "reason": "forged reason", "requester_section": self.wanted.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.exchange.refresh_from_db()
        self.assertEqual(self.exchange.partner_id, self.partner.pk)
        self.assertEqual(self.exchange.confirmed_fields["reason"], "I taught it before")
        self.assertEqual(self.exchange.requester_section_id, self.offered.pk)
        self.client.force_login(self.other)
        response = self.client.get(reverse("exchange:request_detail", args=[self.exchange.pk]))
        self.assertEqual(response.status_code, 404)

    def test_second_active_request_for_same_course_is_blocked(self):
        self.send()
        duplicate = self.draft()
        with self.assertRaises(ValidationError):
            self.send(duplicate, self.alternative)
        duplicate.refresh_from_db()
        self.assertEqual(duplicate.status, RequestStatus.SUBMITTED)
        self.assertIsNone(duplicate.partner_id)

    def test_pending_review_also_blocks_another_partner(self):
        self.accept()
        with self.assertRaises(ValidationError):
            self.send(self.draft(), self.alternative)

    def test_partner_decline_allows_a_new_partner_request(self):
        self.send()
        respond_to_request(partner=self.partner, request_id=self.exchange.pk, response="DECLINED")
        sent = self.send(self.draft(), self.alternative)
        self.assertEqual(sent.partner_id, self.other.pk)

    def test_coordinator_rejection_allows_a_new_request(self):
        self.accept()
        decide_request(coordinator=self.coordinator, request_id=self.exchange.pk,
                       action="REJECT", reason="Not suitable")
        self.assertEqual(self.send(self.draft()).status, RequestStatus.AWAITING_PARTNER)

    def test_cancellation_releases_the_course_guard(self):
        self.send()
        cancel_request(requester=self.owner, request_id=self.exchange.pk)
        self.assertEqual(self.send(self.draft()).status, RequestStatus.AWAITING_PARTNER)

    def test_unrelated_offered_course_is_not_blocked(self):
        self.send()
        extra = Course.objects.create(code="CSE103", title="Data")
        section = CourseSection.objects.create(
            section_id="D", course=extra,
            section_number="1", semester="Fall 2026",
            assigned_faculty=self.owner,
            weekday=3, start_time=time(9), end_time=time(10, 30),
        )
        other = self.draft()
        result = confirm_request(requester=self.owner, request_id=other.pk,
            requester_section_id=section.pk, partner_section_id=self.alternative.pk,
            desired_course_id=self.desired.pk, reason="Different course")
        self.assertEqual(result.status, RequestStatus.AWAITING_PARTNER)

    def test_missing_reason_requires_only_clarification(self):
        self.exchange.extracted_fields["reason"] = {"value": None, "source_quote": None}
        self.exchange.save(update_fields=["extracted_fields"])
        resolved = resolve_draft(requester=self.owner, exchange=self.exchange)
        self.assertTrue(resolved["issues"])
        self.assertEqual(list(resolved["candidates"]), [])
        corrected = correct_draft(requester=self.owner, request_id=self.exchange.pk,
            values={"current_course": "CSE101", "desired_course": "CSE102", "reason": "Experience"})
        self.assertFalse(resolve_draft(requester=self.owner, exchange=corrected)["issues"])
        self.assertEqual(corrected.original_text, self.exchange.original_text)

    def test_ambiguous_section_requires_explicit_disambiguation(self):
        second = CourseSection.objects.create(
            section_id="D", course=self.current,
            section_number="2", semester="Fall 2026",
            assigned_faculty=self.owner,
            weekday=3, start_time=time(9), end_time=time(10, 30),
        )
        self.assertTrue(resolve_draft(requester=self.owner, exchange=self.exchange)["issues"])
        values = {"current_course": "CSE101", "desired_course": "CSE102", "reason": "Experience",
                  "requester_section_id": second.pk}
        corrected = correct_draft(requester=self.owner, request_id=self.exchange.pk, values=values)
        self.assertEqual(resolve_draft(requester=self.owner, exchange=corrected)["offered_section"], second)

    def test_dashboard_has_navigation_and_schedule_not_requests_table(self):
        response = self.client.get(reverse("exchange:dashboard"))
        self.assertContains(response, 'href="/requests/new/"')
        self.assertContains(response, 'href="/requests/"')
        self.assertContains(response, 'href="/notifications/"')
        self.assertContains(response, "Monday")
        self.assertNotContains(response, "Your exchange requests")
        self.assertNotIn("exchange_requests", response.context)

    def test_approval_notifies_both_participants(self):
        self.accept()
        decide_request(coordinator=self.coordinator, request_id=self.exchange.pk, action="APPROVE")
        notices = Notification.objects.filter(request=self.exchange, kind="APPROVED")
        self.assertCountEqual(notices.values_list("recipient_id", flat=True), [self.owner.pk, self.partner.pk])
        self.assertTrue(all(notice.read_at is None for notice in notices))

    def test_rejection_notification_includes_reason(self):
        self.accept()
        decide_request(coordinator=self.coordinator, request_id=self.exchange.pk,
                       action="REJECT", reason="Review reason")
        notices = Notification.objects.filter(request=self.exchange, kind="REJECTED")
        self.assertEqual(notices.count(), 2)
        self.assertIn("Review reason", notices.first().message)

    def test_notification_is_private_and_get_does_not_mark_read(self):
        self.send()
        notice = Notification.objects.get(recipient=self.partner, kind="REQUEST_RECEIVED")
        self.assertEqual(self.client.post(reverse("exchange:notification_read", args=[notice.pk])).status_code, 404)
        self.client.force_login(self.partner)
        self.assertEqual(self.client.get(reverse("exchange:notification_read", args=[notice.pk])).status_code, 405)
        notice.refresh_from_db()
        self.assertIsNone(notice.read_at)
        self.assertEqual(self.client.post(reverse("exchange:notification_read", args=[notice.pk])).status_code, 302)
        notice.refresh_from_db()
        self.assertIsNotNone(notice.read_at)

    def test_notification_badge_and_mark_all_are_scoped(self):
        self.send()
        self.client.force_login(self.partner)
        response = self.client.get(reverse("exchange:notifications"))
        self.assertEqual(response.context["unread_notifications"], 1)
        self.assertContains(response, "New exchange request")
        self.client.post(reverse("exchange:notifications_read_all"))
        self.assertEqual(self.partner.exchange_notifications.filter(read_at=None).count(), 0)

    def test_partial_and_backwards_schedules_are_rejected(self):
        for changes in ({"end_time": time(8)}, {"weekday": None}, {"start_time": None}):
            with self.subTest(changes=changes):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    CourseSection.objects.filter(pk=self.offered.pk).update(**changes)

    def test_old_decisions_can_be_backfilled_without_duplicate_notifications(self):
        from importlib import import_module
        from django.apps import apps
        from exchange.models import Decision
        self.accept()
        decide_request(coordinator=self.coordinator, request_id=self.exchange.pk,
                       action="REJECT", reason="Historical outcome")
        decision = Decision.objects.get(request=self.exchange)
        Notification.objects.filter(request=self.exchange, kind="REJECTED").delete()
        migrate = import_module("exchange.migrations.0005_existing_decision_notifications")
        migrate.backfill_notifications(apps, None)
        migrate.backfill_notifications(apps, None)
        notices = Notification.objects.filter(request=self.exchange, kind="REJECTED")
        self.assertEqual(notices.count(), 2)
        self.assertEqual(notices.first().created_at, decision.created_at)
        self.exchange.refresh_from_db()
        self.assertEqual(self.exchange.status, RequestStatus.REJECTED)

    def test_summary_sources_include_actual_schedule(self):
        from exchange.ai.summary_services import read_review_sources
        self.accept()
        sources = read_review_sources(coordinator=self.coordinator, request_id=self.exchange.pk)
        source = sources[f"section:{self.offered.pk}"]
        self.assertEqual(source["weekday"], "Monday")
        self.assertEqual(source["start_time"], "09:00:00")
