"""Browser checks for confirmation, consent, visibility, and cancellation."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse

from exchange.models import Course, CourseSection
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
        )
        cls.wanted = CourseSection.objects.create(
            section_id="CSE102-F2026-1",
            course=cls.desired_course,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=cls.partner,
        )
        cls.other_semester = CourseSection.objects.create(
            section_id="CSE102-S2027-1",
            course=cls.desired_course,
            section_number="1",
            semester="Spring 2027",
            assigned_faculty=cls.partner,
        )

    def setUp(self):
        self.exchange = submit_request(
            requester=self.requester,
            original_text="Please exchange CSE101 for CSE102.",
        )
        self.exchange.extracted_fields = {
            "current_course": {"value": "CSE101", "source_quote": "CSE101"},
            "desired_course": {"value": "CSE102", "source_quote": "CSE102"},
            "reason": {"value": "Teaching interests", "source_quote": "Teaching interests"},
        }
        self.exchange.save(update_fields=["extracted_fields"])

    def url(self, name):
        return reverse(
            f"exchange:{name}",
            args=[self.exchange.pk],
        )

    def confirmation_data(self):
        return {
            "requester_section": self.offered.pk,
            "desired_course": self.desired_course.pk,
            "partner_section": self.wanted.pk,
            "reason": "Better alignment with my teaching interests.",
        }

    def confirm_using_service(self):
        return confirm_request(
            requester=self.requester,
            request_id=self.exchange.pk,
            requester_section_id=self.offered.pk,
            partner_section_id=self.wanted.pk,
            desired_course_id=self.desired_course.pk,
            reason="Better alignment with my teaching interests.",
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

        response = self.client.get(
            self.url("request_confirm"),
            {
                "requester_section": self.offered.pk,
                "desired_course": self.desired_course.pk,
            },
        )

        self.assertEqual(response.status_code, 200)

        candidates = response.context["candidates"]

        self.assertEqual(
            list(candidates.values_list("pk", flat=True)),
            [self.wanted.pk],
        )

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

        data = {"partner_section_id": self.other_semester.pk}

        response = self.client.post(
            self.url("request_send"),
            data,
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