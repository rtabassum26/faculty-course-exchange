"""Tests for partner lookup and human confirmation."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from exchange.models import Course, CourseSection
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

        self.exchange.refresh_from_db()
        self.assertEqual(self.exchange.status, RequestStatus.SUBMITTED)
        self.assertEqual(self.exchange.history.count(), 1)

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