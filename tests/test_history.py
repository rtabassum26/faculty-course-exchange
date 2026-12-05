"""Tests for coordinator history and request visibility."""

from datetime import time

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from exchange.models import Course, CourseSection, HistoryEvent
from exchange.services.confirmation import confirm_request
from exchange.services.decisions import decide_request
from exchange.services.requests import cancel_request, submit_request
from exchange.services.responses import respond_to_request
from exchange.states import PartnerResponse, RequestStatus


class HistoryPrivacyTests(TestCase):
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

        cls.requester = User.objects.create_user(
            username="faculty01",
            first_name="Ayesha",
            last_name="Rahman",
        )
        cls.partner = User.objects.create_user(
            username="faculty02",
            first_name="Daniel",
            last_name="Ahmed",
        )
        cls.coordinator = User.objects.create_user(
            username="coordinator",
        )

        cls.requester.groups.add(faculty_group)
        cls.partner.groups.add(faculty_group)
        cls.coordinator.groups.add(coordinator_group)

        current = Course.objects.create(
            code="CSE101",
            title="Programming",
        )
        desired = Course.objects.create(
            code="CSE102",
            title="Object-Oriented Programming",
        )

        cls.offered = CourseSection.objects.create(
            section_id="CSE101-F2026-1",
            course=current,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=cls.requester,
            weekday=0,
            start_time=time(9),
            end_time=time(10, 30),
        )
        cls.wanted = CourseSection.objects.create(
            section_id="CSE102-F2026-1",
            course=desired,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=cls.partner,
            weekday=1,
            start_time=time(11),
            end_time=time(12, 30),
        )

    def setUp(self):
        # This exchange has reached coordinator review.
        exchange = submit_request(
            requester=self.requester,
            original_text="Exchange CSE101 for CSE102.",
        )
        confirm_request(
            requester=self.requester,
            request_id=exchange.pk,
            requester_section_id=self.offered.pk,
            partner_section_id=self.wanted.pk,
            desired_course_id=self.wanted.course_id,
            reason="Teaching experience.",
        )
        self.reviewable = respond_to_request(
            partner=self.partner,
            request_id=exchange.pk,
            response=PartnerResponse.ACCEPTED,
        )

        # This request has never been sent.
        self.draft = submit_request(
            requester=self.requester,
            original_text="PRIVATE UNSENT DRAFT",
        )

        # A separate reverse proposal is still awaiting partner acceptance.
        awaiting = submit_request(
            requester=self.partner,
            original_text="Exchange CSE102 for CSE101.",
        )
        self.awaiting = confirm_request(
            requester=self.partner,
            request_id=awaiting.pk,
            requester_section_id=self.wanted.pk,
            partner_section_id=self.offered.pk,
            desired_course_id=self.offered.course_id,
            reason="Different teaching interests.",
        )

        self.client.force_login(self.coordinator)

    def history_url(self):
        return reverse("exchange:history")

    def request_url(self, name, exchange):
        return reverse(
            f"exchange:{name}",
            args=[exchange.pk],
        )

    def test_anonymous_user_must_log_in_for_history(self):
        self.client.logout()

        response = self.client.get(self.history_url())

        self.assertEqual(response.status_code, 302)
        self.assertIn("next=", response.url)

    def test_faculty_cannot_open_history_directly(self):
        for user in (self.requester, self.partner):
            with self.subTest(user=user.username):
                self.client.force_login(user)

                response = self.client.get(self.history_url())

                self.assertEqual(response.status_code, 403)

    def test_coordinator_group_without_permission_cannot_open_history(self):
        permission = Permission.objects.get(
            content_type__app_label="exchange",
            content_type__model="exchangerequest",
            codename="review_exchange",
        )
        Group.objects.get(name="Coordinator").permissions.remove(
            permission,
        )

        response = self.client.get(self.history_url())

        self.assertEqual(response.status_code, 403)

    def test_coordinator_history_shows_only_reviewable_exchanges(self):
        response = self.client.get(self.history_url())

        self.assertEqual(response.status_code, 200)

        rows = response.context["history_rows"]

        self.assertEqual(len(rows), 3)
        self.assertEqual(
            {row["request_id"] for row in rows},
            {self.reviewable.pk},
        )
        self.assertNotContains(response, "PRIVATE UNSENT DRAFT")

    def test_history_displays_names_and_readable_activity(self):
        response = self.client.get(self.history_url())

        self.assertContains(response, "Ayesha Rahman")
        self.assertContains(response, "Daniel Ahmed")
        self.assertContains(response, "Partner accepted the exchange")
        self.assertNotContains(response, "<strong>PARTNER_ACCEPTED</strong>")
        self.assertNotContains(response, "<strong>REQUEST_SUBMITTED</strong>")

    def test_history_does_not_render_raw_audit_details(self):
        HistoryEvent.objects.filter(
            request=self.reviewable,
        ).update(
            details={"internal_marker": "RAW_AUDIT_PAYLOAD"},
        )

        response = self.client.get(self.history_url())

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "RAW_AUDIT_PAYLOAD")
        self.assertNotContains(response, "internal_marker")

    def test_history_filters_by_actor(self):
        response = self.client.get(
            self.history_url(),
            {"q": "Daniel"},
        )

        rows = response.context["history_rows"]

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["actor_id"], self.partner.username)

    def test_history_filters_by_request_number(self):
        response = self.client.get(
            self.history_url(),
            {"q": f"#{self.reviewable.pk}"},
        )

        rows = response.context["history_rows"]

        self.assertEqual(len(rows), 3)
        self.assertTrue(
            all(
                row["request_id"] == self.reviewable.pk
                for row in rows
            )
        )

    def test_history_filters_by_action(self):
        response = self.client.get(
            self.history_url(),
            {"action": "PARTNER_ACCEPTED"},
        )

        rows = response.context["history_rows"]

        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["action_label"],
            "Partner accepted the exchange",
        )

    def test_search_cannot_reveal_an_unsent_draft(self):
        response = self.client.get(
            self.history_url(),
            {"q": f"#{self.draft.pk}"},
        )

        self.assertEqual(response.context["history_rows"], [])

    def test_history_paginates_and_preserves_filters(self):
        HistoryEvent.objects.bulk_create([
            HistoryEvent(
                request=self.reviewable,
                actor=self.requester,
                action="DRAFT_CORRECTED",
                previous_state=RequestStatus.SUBMITTED,
                new_state=RequestStatus.SUBMITTED,
            )
            for _ in range(30)
        ])

        parameters = {
            "q": f"#{self.reviewable.pk}",
            "action": "DRAFT_CORRECTED",
        }

        first = self.client.get(self.history_url(), parameters)
        second = self.client.get(
            self.history_url(),
            {**parameters, "page": "2"},
        )

        self.assertEqual(len(first.context["history_rows"]), 25)
        self.assertEqual(len(second.context["history_rows"]), 5)
        self.assertEqual(
            first.context["page_obj"].paginator.count,
            30,
        )
        self.assertIn(
            "action=DRAFT_CORRECTED",
            first.context["filter_query"],
        )

    def test_coordinator_lists_and_counts_exclude_drafts_and_awaiting(self):
        response = self.client.get(reverse("exchange:exchange_list"))

        self.assertEqual(
            list(
                response.context["exchange_requests"].values_list(
                    "pk",
                    flat=True,
                )
            ),
            [self.reviewable.pk],
        )

        dashboard = self.client.get(reverse("exchange:dashboard"))

        self.assertEqual(dashboard.context["pending_count"], 1)
        self.assertEqual(dashboard.context["total_count"], 1)

    def test_coordinator_cannot_open_private_request_urls(self):
        for exchange in (self.draft, self.awaiting):
            for route in (
                "request_detail",
                "request_review",
                "request_decide",
            ):
                with self.subTest(request=exchange.pk, route=route):
                    url = self.request_url(route, exchange)

                    if route == "request_decide":
                        response = self.client.post(
                            url,
                            {"action": "APPROVE"},
                        )
                    else:
                        response = self.client.get(url)

                    self.assertEqual(response.status_code, 404)

    def test_coordinator_detail_url_redirects_to_review(self):
        response = self.client.get(
            self.request_url("request_detail", self.reviewable),
        )

        self.assertRedirects(
            response,
            self.request_url("request_review", self.reviewable),
        )

    def test_history_link_is_only_in_coordinator_navigation(self):
        coordinator_page = self.client.get(
            reverse("exchange:dashboard"),
        )

        self.assertContains(
            coordinator_page,
            f'href="{self.history_url()}"',
        )

        self.client.force_login(self.requester)

        faculty_page = self.client.get(reverse("exchange:dashboard"))

        self.assertNotContains(
            faculty_page,
            f'href="{self.history_url()}"',
        )

    def test_approved_exchange_remains_in_history(self):
        decide_request(
            coordinator=self.coordinator,
            request_id=self.reviewable.pk,
            action="APPROVE",
        )

        response = self.client.get(
            self.history_url(),
            {"action": "REQUEST_APPROVED"},
        )

        rows = response.context["history_rows"]

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["request_id"], self.reviewable.pk)
        self.assertEqual(rows[0]["new_state"], "Approved")

    def test_cancellation_after_acceptance_remains_in_history(self):
        cancel_request(
            requester=self.requester,
            request_id=self.reviewable.pk,
        )

        response = self.client.get(
            self.history_url(),
            {"action": "REQUEST_CANCELLED"},
        )

        rows = response.context["history_rows"]

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["request_id"], self.reviewable.pk)