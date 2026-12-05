"""Tests for partner consent, restrictions, and timetable rechecks."""

from datetime import time

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from exchange.models import Course, CourseSection, Notification
from exchange.services.confirmation import confirm_request
from exchange.services.requests import cancel_request, submit_request
from exchange.services.responses import respond_to_request
from exchange.states import PartnerResponse, RequestStatus


class PartnerResponseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        group = Group.objects.create(name="Faculty")

        cls.requester = User.objects.create_user(username="requester")
        cls.partner = User.objects.create_user(username="partner")

        cls.requester.groups.add(group)
        cls.partner.groups.add(group)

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

        self.exchange = confirm_request(
            requester=self.requester,
            request_id=exchange.pk,
            requester_section_id=self.offered.pk,
            partner_section_id=self.wanted.pk,
            desired_course_id=self.desired_course.pk,
            reason="Better alignment with my teaching interests.",
        )

    def respond(self, response, partner=None):
        return respond_to_request(
            partner=self.partner if partner is None else partner,
            request_id=self.exchange.pk,
            response=response,
        )

    def add_section(self, *, owner, weekday, start_time, end_time):
        course = Course.objects.create(
            code="CSE103",
            title="Data Structures",
        )

        return CourseSection.objects.create(
            section_id="CSE103-F2026-1",
            course=course,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=owner,
            weekday=weekday,
            start_time=start_time,
            end_time=end_time,
        )

    def assert_acceptance_blocked(self):
        """A refused acceptance must not record consent or change assignments."""

        notice_ids = set(
            Notification.objects.filter(
                request=self.exchange,
            ).values_list("pk", flat=True)
        )

        with self.assertRaises(ValidationError):
            self.respond(PartnerResponse.ACCEPTED)

        self.exchange.refresh_from_db()
        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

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

    def test_acceptance_moves_request_to_review_and_logs_actor(self):
        exchange = self.respond(PartnerResponse.ACCEPTED)
        exchange.refresh_from_db()

        self.assertEqual(exchange.status, RequestStatus.PENDING_REVIEW)
        self.assertEqual(
            exchange.partner_response,
            PartnerResponse.ACCEPTED,
        )
        self.assertIsNotNone(exchange.partner_responded_at)

        event = exchange.history.latest("pk")
        self.assertEqual(event.actor_id, self.partner.pk)
        self.assertEqual(event.action, "PARTNER_ACCEPTED")
        self.assertEqual(exchange.history.count(), 3)

    def test_decline_closes_request(self):
        exchange = self.respond(PartnerResponse.DECLINED)

        self.assertEqual(exchange.status, RequestStatus.DECLINED)
        self.assertEqual(
            exchange.partner_response,
            PartnerResponse.DECLINED,
        )
        self.assertEqual(
            exchange.history.latest("pk").action,
            "PARTNER_DECLINED",
        )

    def test_requester_cannot_respond_as_partner(self):
        with self.assertRaises(PermissionDenied):
            self.respond(
                PartnerResponse.ACCEPTED,
                partner=self.requester,
            )

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.AWAITING_PARTNER,
        )
        self.assertEqual(self.exchange.history.count(), 2)

    def test_anonymous_user_cannot_respond(self):
        with self.assertRaises(PermissionDenied):
            self.respond(
                PartnerResponse.ACCEPTED,
                partner=AnonymousUser(),
            )

    def test_invalid_response_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.respond("MAYBE")

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.partner_response,
            PartnerResponse.WAITING,
        )
        self.assertIsNone(self.exchange.partner_responded_at)
        self.assertEqual(self.exchange.history.count(), 2)

    def test_response_cannot_be_changed_after_acceptance(self):
        self.respond(PartnerResponse.ACCEPTED)

        with self.assertRaises(ValidationError):
            self.respond(PartnerResponse.DECLINED)

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.PENDING_REVIEW,
        )
        self.assertEqual(self.exchange.history.count(), 3)

    def test_cancelled_request_cannot_receive_response(self):
        cancel_request(
            requester=self.requester,
            request_id=self.exchange.pk,
        )

        with self.assertRaises(ValidationError):
            self.respond(PartnerResponse.ACCEPTED)

        self.exchange.refresh_from_db()
        self.assertEqual(
            self.exchange.status,
            RequestStatus.CANCELLED,
        )
        self.assertEqual(
            self.exchange.partner_response,
            PartnerResponse.WAITING,
        )

    def test_acceptance_does_not_change_assignments_or_versions(self):
        self.respond(PartnerResponse.ACCEPTED)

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

    def test_new_requester_conflict_blocks_acceptance(self):
        self.add_section(
            owner=self.requester,
            weekday=1,
            start_time=time(12),
            end_time=time(13),
        )

        self.assert_acceptance_blocked()

    def test_new_partner_conflict_blocks_acceptance(self):
        self.add_section(
            owner=self.partner,
            weekday=0,
            start_time=time(10),
            end_time=time(11),
        )

        self.assert_acceptance_blocked()

    def test_missing_schedule_after_sending_blocks_acceptance(self):
        CourseSection.objects.filter(pk=self.wanted.pk).update(
            weekday=None,
            start_time=None,
            end_time=None,
        )

        self.assert_acceptance_blocked()

    def test_decline_remains_available_after_conflict_blocks_acceptance(self):
        self.add_section(
            owner=self.partner,
            weekday=0,
            start_time=time(10),
            end_time=time(11),
        )

        self.assert_acceptance_blocked()

        exchange = self.respond(PartnerResponse.DECLINED)
        exchange.refresh_from_db()

        self.assertEqual(exchange.status, RequestStatus.DECLINED)
        self.assertEqual(
            exchange.partner_response,
            PartnerResponse.DECLINED,
        )
        self.assertIsNotNone(exchange.partner_responded_at)
        self.assertEqual(exchange.history.count(), 3)

    def test_acceptance_succeeds_after_conflict_is_resolved(self):
        additional = self.add_section(
            owner=self.requester,
            weekday=1,
            start_time=time(12),
            end_time=time(13),
        )

        self.assert_acceptance_blocked()

        # Move the additional class to a different day.
        additional.weekday = 2
        additional.save(update_fields=["weekday"])

        exchange = self.respond(PartnerResponse.ACCEPTED)

        self.assertEqual(exchange.status, RequestStatus.PENDING_REVIEW)
        self.assertEqual(
            exchange.partner_response,
            PartnerResponse.ACCEPTED,
        )
        self.assertEqual(exchange.history.count(), 3)