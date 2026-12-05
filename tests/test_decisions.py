"""Verify coordinator authority, swaps, timetable checks, and rollback."""

from datetime import time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError
from django.test import TestCase

from exchange.models import (
    Course,
    CourseSection,
    Decision,
    ExchangeRequest,
    Notification,
)
from exchange.services.confirmation import confirm_request
from exchange.services.decisions import decide_request
from exchange.services.requests import cancel_request, submit_request
from exchange.services.responses import respond_to_request
from exchange.states import PartnerResponse, RequestStatus


class DecisionTests(TestCase):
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

    def make_exchange(self, *, accept=True):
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
            reason="Better alignment with my teaching interests.",
        )

        if accept:
            exchange = respond_to_request(
                partner=self.partner,
                request_id=exchange.pk,
                response=PartnerResponse.ACCEPTED,
            )

        return exchange

    def decide(self, *, action=Decision.Action.APPROVE, reason=""):
        return decide_request(
            coordinator=self.coordinator,
            request_id=self.exchange.pk,
            action=action,
            reason=reason,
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

    def assert_original_assignments(self):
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

    def assert_approval_blocked(self):
        """A timetable refusal must leave the accepted exchange unchanged."""

        notice_ids = set(
            Notification.objects.filter(
                request=self.exchange,
            ).values_list("pk", flat=True)
        )

        with self.assertRaises(ValidationError):
            self.decide()

        self.exchange.refresh_from_db()

        self.assertEqual(
            self.exchange.status,
            RequestStatus.PENDING_REVIEW,
        )
        self.assertEqual(
            self.exchange.partner_response,
            PartnerResponse.ACCEPTED,
        )
        self.assertFalse(
            Decision.objects.filter(request=self.exchange).exists()
        )
        self.assertEqual(self.exchange.history.count(), 3)

        self.assertSetEqual(
            set(
                Notification.objects.filter(
                    request=self.exchange,
                ).values_list("pk", flat=True)
            ),
            notice_ids,
        )

        self.assert_original_assignments()

    def test_approval_swaps_both_assignments_and_records_decision(self):
        exchange = self.decide()

        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

        self.assertEqual(exchange.status, RequestStatus.APPROVED)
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
        self.assertEqual(exchange.decision.action, Decision.Action.APPROVE)
        self.assertEqual(
            exchange.decision.coordinator_id,
            self.coordinator.pk,
        )
        self.assertEqual(exchange.history.count(), 4)

    def test_rejection_preserves_assignments_and_records_reason(self):
        exchange = self.decide(
            action=Decision.Action.REJECT,
            reason="  This exchange cannot be accommodated.  ",
        )

        self.assertEqual(exchange.status, RequestStatus.REJECTED)
        self.assertEqual(
            exchange.decision.reason,
            "This exchange cannot be accommodated.",
        )
        self.assert_original_assignments()

    def test_rejection_requires_nonblank_reason(self):
        with self.assertRaises(ValidationError):
            self.decide(action=Decision.Action.REJECT, reason="  ")

        self.assertFalse(Decision.objects.exists())
        self.assert_original_assignments()

    def test_faculty_cannot_approve(self):
        with self.assertRaises(PermissionDenied):
            decide_request(
                coordinator=self.requester,
                request_id=self.exchange.pk,
                action=Decision.Action.APPROVE,
            )

        self.assert_original_assignments()

    def test_partner_acceptance_is_required(self):
        cancel_request(
            requester=self.requester,
            request_id=self.exchange.pk,
        )
        awaiting = self.make_exchange(accept=False)

        with self.assertRaises(ValidationError):
            decide_request(
                coordinator=self.coordinator,
                request_id=awaiting.pk,
                action=Decision.Action.APPROVE,
            )

        self.assert_original_assignments()

    def test_repeated_approval_cannot_swap_assignments_back(self):
        self.decide()

        with self.assertRaises(ValidationError):
            self.decide()

        self.offered.refresh_from_db()
        self.assertEqual(
            self.offered.assigned_faculty_id,
            self.partner.pk,
        )
        self.assertEqual(self.offered.assignment_version, 2)
        self.assertEqual(Decision.objects.count(), 1)

    def test_changed_owner_causes_conflict(self):
        CourseSection.objects.filter(pk=self.wanted.pk).update(
            assigned_faculty=self.requester,
        )

        exchange = self.decide()
        exchange.refresh_from_db()

        self.assertEqual(exchange.status, RequestStatus.CONFLICTED)
        self.assertFalse(Decision.objects.exists())
        self.assertEqual(
            exchange.history.latest("pk").action,
            "APPROVAL_CONFLICT",
        )

        self.offered.refresh_from_db()
        self.assertEqual(
            self.offered.assigned_faculty_id,
            self.requester.pk,
        )

    def test_changed_version_causes_conflict_even_with_same_owner(self):
        CourseSection.objects.filter(pk=self.offered.pk).update(
            assignment_version=2,
        )

        exchange = self.decide()
        exchange.refresh_from_db()

        self.assertEqual(exchange.status, RequestStatus.CONFLICTED)
        self.assertFalse(Decision.objects.exists())

    def test_failure_after_section_updates_rolls_back_entire_approval(self):
        notice_ids = set(
            Notification.objects.filter(
                request=self.exchange,
            ).values_list("pk", flat=True)
        )

        with patch(
            "exchange.services.decisions.Decision.objects.create",
            side_effect=DatabaseError("Simulated decision-write failure"),
        ):
            with self.assertRaises(DatabaseError):
                self.decide()

        self.exchange.refresh_from_db()

        self.assertEqual(
            self.exchange.status,
            RequestStatus.PENDING_REVIEW,
        )
        self.assertFalse(Decision.objects.exists())
        self.assertEqual(self.exchange.history.count(), 3)
        self.assertSetEqual(
            set(
                Notification.objects.filter(
                    request=self.exchange,
                ).values_list("pk", flat=True)
            ),
            notice_ids,
        )
        self.assert_original_assignments()

    def test_cancelled_request_cannot_be_approved(self):
        cancel_request(
            requester=self.requester,
            request_id=self.exchange.pk,
        )

        with self.assertRaises(ValidationError):
            self.decide()

        self.assert_original_assignments()

    def test_second_request_conflicts_after_first_uses_assignments(self):
        # Simulate a duplicate imported from the older workflow.
        competing = ExchangeRequest.objects.get(pk=self.exchange.pk)
        competing.pk = None
        competing.save()

        self.decide()

        result = decide_request(
            coordinator=self.coordinator,
            request_id=competing.pk,
            action=Decision.Action.APPROVE,
        )
        result.refresh_from_db()

        self.assertEqual(result.status, RequestStatus.CONFLICTED)
        self.assertEqual(Decision.objects.count(), 1)

        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

        self.assertEqual(self.offered.assignment_version, 2)
        self.assertEqual(self.wanted.assignment_version, 2)

    def test_new_requester_conflict_after_acceptance_blocks_approval(self):
        self.add_section(
            owner=self.requester,
            weekday=1,
            start_time=time(12),
            end_time=time(13),
        )

        self.assert_approval_blocked()

    def test_new_partner_conflict_after_acceptance_blocks_approval(self):
        self.add_section(
            owner=self.partner,
            weekday=0,
            start_time=time(10),
            end_time=time(11),
        )

        self.assert_approval_blocked()

    def test_missing_schedule_after_acceptance_blocks_approval(self):
        CourseSection.objects.filter(pk=self.wanted.pk).update(
            weekday=None,
            start_time=None,
            end_time=None,
        )

        self.assert_approval_blocked()

    def test_rejection_remains_available_when_timetable_is_blocked(self):
        self.add_section(
            owner=self.partner,
            weekday=0,
            start_time=time(10),
            end_time=time(11),
        )

        self.assert_approval_blocked()

        exchange = self.decide(
            action=Decision.Action.REJECT,
            reason="The proposed exchange creates a timetable conflict.",
        )

        self.assertEqual(exchange.status, RequestStatus.REJECTED)
        self.assertEqual(exchange.decision.action, Decision.Action.REJECT)
        self.assertEqual(exchange.history.count(), 4)
        self.assert_original_assignments()

    def test_approval_succeeds_after_conflict_is_resolved(self):
        additional = self.add_section(
            owner=self.requester,
            weekday=1,
            start_time=time(12),
            end_time=time(13),
        )

        self.assert_approval_blocked()

        additional.weekday = 2
        additional.save(update_fields=["weekday"])

        exchange = self.decide()

        self.assertEqual(exchange.status, RequestStatus.APPROVED)

        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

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

    def test_back_to_back_class_after_acceptance_allows_approval(self):
        self.add_section(
            owner=self.requester,
            weekday=1,
            start_time=time(12, 30),
            end_time=time(14),
        )

        exchange = self.decide()

        self.assertEqual(exchange.status, RequestStatus.APPROVED)