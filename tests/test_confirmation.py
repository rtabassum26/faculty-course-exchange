"""Tests for partner lookup, confirmation, and timetable protection."""

from datetime import time

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from exchange.models import Course, CourseSection, Notification
from exchange.services.confirmation import confirm_request
from exchange.services.lookup import candidate_sections
from exchange.services.requests import submit_request
from exchange.states import RequestStatus


class ConfirmationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        group = Group.objects.create(name="Faculty")

        cls.requester = User.objects.create_user(username="requester")
        cls.partner = User.objects.create_user(username="partner")

        cls.requester.groups.add(group)
        cls.partner.groups.add(group)

        cls.current_course = Course.objects.create(
            code="CSE101",
            title="Programming",
        )
        cls.desired_course = Course.objects.create(
            code="CSE102",
            title="Object-Oriented Programming",
        )

        cls.offered = CourseSection.objects.create(
            section_id="CSE101-F2026-1",
            course=cls.current_course,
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
            original_text="Please exchange CSE101 for CSE102.",
        )

    def confirm(self, **overrides):
        arguments = {
            "requester": self.requester,
            "request_id": self.exchange.pk,
            "requester_section_id": self.offered.pk,
            "partner_section_id": self.wanted.pk,
            "desired_course_id": self.desired_course.pk,
            "reason": "Better alignment with my teaching interests.",
        }
        arguments.update(overrides)
        return confirm_request(**arguments)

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

    def assert_unsent(self):
        """A blocked send must leave the draft and assignments intact."""

        self.exchange.refresh_from_db()
        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

        self.assertEqual(self.exchange.status, RequestStatus.SUBMITTED)
        self.assertIsNone(self.exchange.partner_id)
        self.assertIsNone(self.exchange.confirmed_at)
        self.assertEqual(self.exchange.confirmed_fields, {})
        self.assertEqual(self.exchange.history.count(), 1)

        self.assertFalse(
            Notification.objects.filter(request=self.exchange).exists()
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

    def test_lookup_returns_only_matching_semester(self):
        candidates = candidate_sections(
            requester=self.requester,
            requester_section_id=self.offered.pk,
            desired_course_id=self.desired_course.pk,
        )

        self.assertEqual(
            list(candidates.values_list("pk", flat=True)),
            [self.wanted.pk],
        )

    def test_valid_confirmation_preserves_assignments_and_original(self):
        exchange = self.confirm()

        self.assertEqual(exchange.status, RequestStatus.AWAITING_PARTNER)
        self.assertEqual(exchange.partner_id, self.partner.pk)
        self.assertEqual(exchange.expected_requester_version, 1)
        self.assertEqual(exchange.expected_partner_version, 1)
        self.assertEqual(
            exchange.original_text,
            "Please exchange CSE101 for CSE102.",
        )
        self.assertEqual(exchange.history.count(), 2)
        self.assertIsNotNone(exchange.confirmed_at)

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

    def test_other_faculty_cannot_confirm(self):
        with self.assertRaises(PermissionDenied):
            self.confirm(requester=self.partner)

    def test_sections_must_have_same_semester(self):
        with self.assertRaises(ValidationError):
            self.confirm(partner_section_id=self.other_semester.pk)

        self.assert_unsent()

    def test_selected_section_must_match_desired_course(self):
        with self.assertRaises(ValidationError):
            self.confirm(desired_course_id=self.current_course.pk)

    def test_blank_reason_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.confirm(reason="   ")

    def test_sent_request_cannot_be_confirmed_again(self):
        self.confirm()

        with self.assertRaises(ValidationError):
            self.confirm(reason="Changed reason")

        self.assertEqual(self.exchange.history.count(), 2)

    def test_missing_schedule_blocks_sending(self):
        CourseSection.objects.filter(pk=self.wanted.pk).update(
            weekday=None,
            start_time=None,
            end_time=None,
        )

        with self.assertRaises(ValidationError) as caught:
            self.confirm()

        self.assertIn(
            "schedule",
            " ".join(caught.exception.messages).lower(),
        )
        self.assert_unsent()

    def test_requester_timetable_conflict_blocks_sending(self):
        self.add_section(
            owner=self.requester,
            weekday=1,
            start_time=time(12),
            end_time=time(13),
        )

        with self.assertRaises(ValidationError) as caught:
            self.confirm()

        self.assertIn(
            "overlap",
            " ".join(caught.exception.messages).lower(),
        )
        self.assert_unsent()

    def test_partner_timetable_conflict_blocks_sending(self):
        self.add_section(
            owner=self.partner,
            weekday=0,
            start_time=time(10),
            end_time=time(11),
        )

        with self.assertRaises(ValidationError) as caught:
            self.confirm()

        self.assertIn(
            "overlap",
            " ".join(caught.exception.messages).lower(),
        )
        self.assert_unsent()

    def test_back_to_back_classes_allow_sending(self):
        self.add_section(
            owner=self.requester,
            weekday=1,
            start_time=time(12, 30),
            end_time=time(14),
        )

        exchange = self.confirm()

        self.assertEqual(exchange.status, RequestStatus.AWAITING_PARTNER)

    def test_outgoing_section_is_removed_before_checking_overlap(self):
        # These sections overlap, but neither faculty will retain both.
        CourseSection.objects.filter(pk=self.wanted.pk).update(
            weekday=0,
            start_time=time(9, 30),
            end_time=time(11),
        )

        exchange = self.confirm()

        self.assertEqual(exchange.status, RequestStatus.AWAITING_PARTNER)