"""Browser tests for coordinator review and decisions."""

from datetime import time

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase
from django.urls import reverse

from exchange.models import Course, CourseSection, Decision, Notification
from exchange.services.confirmation import confirm_request
from exchange.services.requests import submit_request
from exchange.services.responses import respond_to_request
from exchange.states import PartnerResponse, RequestStatus


class CoordinatorPageTests(TestCase):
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
        exchange = submit_request(
            requester=self.requester,
            original_text="Please exchange CSE101 for CSE102.",
        )
        exchange = confirm_request(
            requester=self.requester,
            request_id=exchange.pk,
            requester_section_id=self.offered.pk,
            partner_section_id=self.wanted.pk,
            desired_course_id=self.desired_course.pk,
            reason="Teaching interests.",
        )
        self.exchange = respond_to_request(
            partner=self.partner,
            request_id=exchange.pk,
            response=PartnerResponse.ACCEPTED,
        )

        self.client.force_login(self.coordinator)

    def url(self, name):
        return reverse(
            f"exchange:{name}",
            args=[self.exchange.pk],
        )

    def add_conflicting_section(self):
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
            weekday=1,
            start_time=time(12),
            end_time=time(13),
        )

    def test_review_displays_sources_and_current_assignments(self):
        response = self.client.get(self.url("request_review"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.exchange.original_text)
        self.assertContains(response, self.offered.section_id)
        self.assertContains(response, self.wanted.section_id)
        self.assertContains(response, "Teaching interests.")
        self.assertTrue(response.context["can_approve"])

    def test_supporting_records_use_readable_fields_instead_of_json(self):
        response = self.client.get(self.url("request_review"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Supporting records")
        self.assertContains(response, "Verified timetable checks")

        for source in response.context["summary_sources"]:
            self.assertIn("title", source)
            self.assertIn("fields", source)

        self.assertNotContains(response, "<pre")
        self.assertNotIn("history", response.context)

    def test_faculty_cannot_review_or_decide(self):
        self.client.force_login(self.requester)

        review = self.client.get(self.url("request_review"))
        decision = self.client.post(
            self.url("request_decide"),
            {"action": "APPROVE"},
        )

        self.assertEqual(review.status_code, 403)
        self.assertEqual(decision.status_code, 403)
        self.assertFalse(Decision.objects.exists())

    def test_approval_from_browser_swaps_assignments(self):
        response = self.client.post(
            self.url("request_decide"),
            {"action": "APPROVE", "reason": ""},
        )

        self.assertRedirects(response, self.url("request_review"))

        self.exchange.refresh_from_db()
        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

        self.assertEqual(self.exchange.status, RequestStatus.APPROVED)
        self.assertEqual(
            self.offered.assigned_faculty_id,
            self.partner.pk,
        )
        self.assertEqual(
            self.wanted.assigned_faculty_id,
            self.requester.pk,
        )
        self.assertEqual(self.offered.assignment_version, 2)
        self.assertEqual(self.wanted.assignment_version, 2)

    def test_rejection_records_reason(self):
        response = self.client.post(
            self.url("request_decide"),
            {"action": "REJECT", "reason": "Cannot accommodate this swap."},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.exchange.refresh_from_db()

        self.assertEqual(self.exchange.status, RequestStatus.REJECTED)
        self.assertEqual(
            self.exchange.decision.reason,
            "Cannot accommodate this swap.",
        )

    def test_blank_rejection_reason_displays_error(self):
        response = self.client.post(
            self.url("request_decide"),
            {"action": "REJECT", "reason": "   "},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A rejection reason is required.")

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.PENDING_REVIEW,
        )
        self.assertFalse(Decision.objects.exists())

    def test_repeated_decision_returns_conflict(self):
        self.client.post(
            self.url("request_decide"),
            {"action": "APPROVE"},
        )
        response = self.client.post(
            self.url("request_decide"),
            {"action": "APPROVE"},
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(Decision.objects.count(), 1)

    def test_stale_assignment_blocks_browser_approval(self):
        CourseSection.objects.filter(pk=self.offered.pk).update(
            assignment_version=2,
        )

        response = self.client.post(
            self.url("request_decide"),
            {"action": "APPROVE"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.exchange.refresh_from_db()

        self.assertEqual(self.exchange.status, RequestStatus.CONFLICTED)
        self.assertFalse(Decision.objects.exists())

    def test_get_cannot_record_decision(self):
        response = self.client.get(self.url("request_decide"))

        self.assertEqual(response.status_code, 405)
        self.assertFalse(Decision.objects.exists())

    def test_decision_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.coordinator)

        response = client.post(
            self.url("request_decide"),
            {"action": "APPROVE"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Decision.objects.exists())

    def test_timetable_conflict_disables_approval_on_review_page(self):
        self.add_conflicting_section()

        response = self.client.get(self.url("request_review"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_decide"])
        self.assertFalse(response.context["can_approve"])
        self.assertTrue(
            response.context["timetable"]["blocking_issues"]
        )

    def test_direct_approval_post_cannot_bypass_timetable_check(self):
        self.add_conflicting_section()

        notice_ids = set(
            Notification.objects.filter(
                request=self.exchange,
            ).values_list("pk", flat=True)
        )

        response = self.client.post(
            self.url("request_decide"),
            {"action": "APPROVE"},
        )

        self.assertEqual(response.status_code, 409)

        self.exchange.refresh_from_db()
        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

        self.assertEqual(
            self.exchange.status,
            RequestStatus.PENDING_REVIEW,
        )
        self.assertFalse(Decision.objects.exists())
        self.assertEqual(self.exchange.history.count(), 3)
        self.assertEqual(
            self.offered.assigned_faculty_id,
            self.requester.pk,
        )
        self.assertEqual(
            self.wanted.assigned_faculty_id,
            self.partner.pk,
        )
        self.assertEqual(self.offered.assignment_version, 1)
        self.assertEqual(self.wanted.assignment_version, 1)

        self.assertSetEqual(
            set(
                Notification.objects.filter(
                    request=self.exchange,
                ).values_list("pk", flat=True)
            ),
            notice_ids,
        )

    def test_rejection_remains_available_with_timetable_conflict(self):
        self.add_conflicting_section()

        response = self.client.post(
            self.url("request_decide"),
            {
                "action": "REJECT",
                "reason": "The proposed timetable has a conflict.",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)

        self.exchange.refresh_from_db()
        self.assertEqual(self.exchange.status, RequestStatus.REJECTED)
        self.assertEqual(
            self.exchange.decision.reason,
            "The proposed timetable has a conflict.",
        )