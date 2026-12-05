"""Browser checks for sending, consent, privacy, and cancellation."""

from datetime import time

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse

from exchange.models import Course, CourseSection, Notification
from exchange.services.confirmation import confirm_request
from exchange.services.requests import submit_request
from exchange.states import PartnerResponse, RequestStatus


class RequestPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        group = Group.objects.create(name="Faculty")

        cls.requester = User.objects.create_user(username="requester")
        cls.partner = User.objects.create_user(username="partner")
        cls.outsider = User.objects.create_user(username="outsider")

        for user in [cls.requester, cls.partner, cls.outsider]:
            user.groups.add(group)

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
        cls.other_semester = CourseSection.objects.create(
            section_id="CSE102-S2027-1",
            course=cls.desired_course,
            section_number="1",
            semester="Spring 2027",
            assigned_faculty=cls.partner,
            weekday=1,
            start_time=time(11),
            end_time=time(12, 30),
        )

    def setUp(self):
        self.exchange = submit_request(
            requester=self.requester,
            original_text=(
                "Please exchange CSE101 for CSE102 "
                "because it matches my teaching interests."
            ),
        )
        self.exchange.extracted_fields = {
            "current_course": {
                "value": "CSE101",
                "source_quote": "CSE101",
            },
            "desired_course": {
                "value": "CSE102",
                "source_quote": "CSE102",
            },
            "reason": {
                "value": "it matches my teaching interests",
                "source_quote": "it matches my teaching interests",
            },
        }
        self.exchange.save(update_fields=["extracted_fields"])

    def url(self, name):
        return reverse(
            f"exchange:{name}",
            args=[self.exchange.pk],
        )

    def confirm_using_service(self):
        return confirm_request(
            requester=self.requester,
            request_id=self.exchange.pk,
            requester_section_id=self.offered.pk,
            partner_section_id=self.wanted.pk,
            desired_course_id=self.desired_course.pk,
            reason="Better alignment with my teaching interests.",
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

    def test_requester_can_view_own_request(self):
        self.client.force_login(self.requester)

        response = self.client.get(self.url("request_detail"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Exchange request")
        self.assertNotContains(response, self.exchange.original_text)

    def test_unrelated_faculty_cannot_view_request(self):
        self.client.force_login(self.outsider)

        response = self.client.get(self.url("request_detail"))

        self.assertEqual(response.status_code, 404)

    def test_unrelated_faculty_cannot_open_confirmation(self):
        self.client.force_login(self.outsider)

        response = self.client.get(self.url("request_confirm"))

        self.assertEqual(response.status_code, 404)

    def test_lookup_page_filters_partner_sections_by_semester(self):
        self.client.force_login(self.requester)

        response = self.client.get(self.url("request_confirm"))

        self.assertEqual(response.status_code, 200)

        candidates = response.context["candidates"]

        self.assertEqual(
            list(candidates.values_list("pk", flat=True)),
            [self.wanted.pk],
        )

        rows = response.context["candidate_rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["section"].pk, self.wanted.pk)
        self.assertTrue(rows[0]["can_send"])

    def test_browser_confirmation_and_partner_acceptance(self):
        self.client.force_login(self.requester)

        response = self.client.post(
            self.url("request_send"),
            {"partner_section_id": self.wanted.pk},
        )

        self.assertRedirects(response, self.url("request_detail"))

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.AWAITING_PARTNER,
        )

        self.client.force_login(self.partner)

        response = self.client.post(
            self.url("request_respond"),
            {"response": PartnerResponse.ACCEPTED},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pending review")

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.PENDING_REVIEW,
        )
        self.assertEqual(self.exchange.history.count(), 3)

        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

        self.assertEqual(
            self.offered.assigned_faculty_id,
            self.requester.pk,
        )
        self.assertEqual(
            self.wanted.assigned_faculty_id,
            self.partner.pk,
        )

    def test_forged_partner_section_is_rejected(self):
        self.client.force_login(self.requester)

        response = self.client.post(
            self.url("request_send"),
            {"partner_section_id": self.other_semester.pk},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "no longer available")

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.SUBMITTED,
        )
        self.assertEqual(self.exchange.history.count(), 1)

    def test_requester_cannot_accept_for_partner(self):
        self.confirm_using_service()
        self.client.force_login(self.requester)

        response = self.client.post(
            self.url("request_respond"),
            {"response": PartnerResponse.ACCEPTED},
        )

        self.assertEqual(response.status_code, 403)

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.AWAITING_PARTNER,
        )

    def test_get_request_cannot_cancel(self):
        self.client.force_login(self.requester)

        response = self.client.get(self.url("request_cancel"))

        self.assertEqual(response.status_code, 405)

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.SUBMITTED,
        )

    def test_requester_can_cancel_with_post(self):
        self.client.force_login(self.requester)

        response = self.client.post(self.url("request_cancel"))

        self.assertRedirects(response, self.url("request_detail"))

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.CANCELLED,
        )

    def test_unrelated_faculty_cannot_cancel_request(self):
        self.client.force_login(self.outsider)

        response = self.client.post(self.url("request_cancel"))

        self.assertEqual(response.status_code, 404)

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.SUBMITTED,
        )

    def test_partner_response_requires_csrf_token(self):
        self.confirm_using_service()

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.partner)

        response = client.post(
            self.url("request_respond"),
            {"response": PartnerResponse.ACCEPTED},
        )

        self.assertEqual(response.status_code, 403)

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.AWAITING_PARTNER,
        )

    def test_request_list_hides_unrelated_requests(self):
        unrelated = submit_request(
            requester=self.outsider,
            original_text="An unrelated faculty request.",
        )

        self.client.force_login(self.requester)

        response = self.client.get(reverse("exchange:exchange_list"))

        visible_ids = list(
            response.context["exchange_requests"].values_list(
                "pk",
                flat=True,
            )
        )

        self.assertIn(self.exchange.pk, visible_ids)
        self.assertNotIn(unrelated.pk, visible_ids)

    def test_faculty_detail_pages_do_not_expose_audit_history(self):
        self.confirm_using_service()

        for user in (self.requester, self.partner):
            with self.subTest(user=user.username):
                self.client.force_login(user)

                response = self.client.get(self.url("request_detail"))

                self.assertEqual(response.status_code, 200)
                self.assertNotIn("history", response.context)
                self.assertNotContains(response, "REQUEST_SUBMITTED")
                self.assertNotContains(response, "EXCHANGE_CONFIRMED")
                self.assertNotContains(response, "Request history")

    def test_conflicting_candidate_cannot_be_sent_from_browser(self):
        self.add_conflicting_section()
        self.client.force_login(self.requester)

        preview = self.client.get(self.url("request_confirm"))

        self.assertEqual(preview.status_code, 200)

        rows = preview.context["candidate_rows"]
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["can_send"])
        self.assertTrue(rows[0]["timetable"]["blocking_issues"])

        # A direct POST must still be blocked if the button is bypassed.
        response = self.client.post(
            self.url("request_send"),
            {"partner_section_id": self.wanted.pk},
        )

        self.assertRedirects(response, self.url("request_confirm"))

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.SUBMITTED,
        )
        self.assertIsNone(self.exchange.partner_id)
        self.assertEqual(self.exchange.history.count(), 1)
        self.assertFalse(
            Notification.objects.filter(request=self.exchange).exists()
        )

    def test_conflict_after_sending_blocks_acceptance_but_allows_decline(self):
        self.confirm_using_service()
        self.add_conflicting_section()
        self.client.force_login(self.partner)

        preview = self.client.get(self.url("request_detail"))

        self.assertEqual(preview.status_code, 200)
        self.assertTrue(preview.context["can_respond"])
        self.assertFalse(preview.context["can_accept"])
        self.assertTrue(
            preview.context["timetable"]["blocking_issues"]
        )

        notice_ids = set(
            Notification.objects.filter(
                request=self.exchange,
            ).values_list("pk", flat=True)
        )

        response = self.client.post(
            self.url("request_respond"),
            {"response": PartnerResponse.ACCEPTED},
        )

        self.assertRedirects(response, self.url("request_detail"))

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.AWAITING_PARTNER,
        )
        self.assertEqual(
            self.exchange.partner_response,
            PartnerResponse.WAITING,
        )
        self.assertIsNone(self.exchange.partner_responded_at)
        self.assertEqual(self.exchange.history.count(), 2)
        self.assertSetEqual(
            set(
                Notification.objects.filter(
                    request=self.exchange,
                ).values_list("pk", flat=True)
            ),
            notice_ids,
        )

        response = self.client.post(
            self.url("request_respond"),
            {"response": PartnerResponse.DECLINED},
        )

        self.assertRedirects(response, self.url("request_detail"))

        self.exchange.refresh_from_db()
        self.assertEqual(self.exchange.status, RequestStatus.DECLINED)

        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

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