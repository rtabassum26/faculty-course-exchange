"""PostgreSQL tests using separate connections and concurrent actions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import time
from threading import Barrier
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection, connections
from django.test import TransactionTestCase

from exchange.models import Course, CourseSection, Decision, ExchangeRequest
from exchange.services.confirmation import confirm_request
from exchange.services.decisions import decide_request
from exchange.services.requests import cancel_request, submit_request
from exchange.services.responses import respond_to_request
from exchange.states import PartnerResponse, RequestStatus


@skipUnless(
    connection.vendor == "postgresql",
    "These concurrency tests require PostgreSQL.",
)
class ConcurrentExchangeTests(TransactionTestCase):
    def setUp(self):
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

        self.requester = User.objects.create_user(username="requester")
        self.partner = User.objects.create_user(username="partner")
        self.coordinator = User.objects.create_user(username="coordinator")

        self.requester.groups.add(faculty_group)
        self.partner.groups.add(faculty_group)
        self.coordinator.groups.add(coordinator_group)

        current_course = Course.objects.create(
            code="CSE101",
            title="Programming",
        )
        self.desired_course = Course.objects.create(
            code="CSE102",
            title="Object-Oriented Programming",
        )

        self.offered = CourseSection.objects.create(
            section_id="CSE101-F2026-1",
            course=current_course,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=self.requester,
            weekday=0,
            start_time=time(9),
            end_time=time(10, 30),
        )
        self.wanted = CourseSection.objects.create(
            section_id="CSE102-F2026-1",
            course=self.desired_course,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=self.partner,
            weekday=1,
            start_time=time(11),
            end_time=time(12, 30),
        )

    def make_accepted_exchange(self, *, offered=None, wanted=None):
        offered = self.offered if offered is None else offered
        wanted = self.wanted if wanted is None else wanted

        exchange = submit_request(
            requester=self.requester,
            original_text=(
                f"Exchange {offered.course.code} "
                f"for {wanted.course.code}."
            ),
        )

        exchange = confirm_request(
            requester=self.requester,
            request_id=exchange.pk,
            requester_section_id=offered.pk,
            partner_section_id=wanted.pk,
            desired_course_id=wanted.course_id,
            reason="Teaching interests.",
        )

        return respond_to_request(
            partner=wanted.assigned_faculty,
            request_id=exchange.pk,
            response=PartnerResponse.ACCEPTED,
        )

    @staticmethod
    def run_action(operation, request_id, actor_id, barrier):
        """Use a separate connection; database errors must fail the test."""

        close_old_connections()

        try:
            with connections["default"].cursor() as cursor:
                cursor.execute("SET statement_timeout = '10s'")
                cursor.execute("SET lock_timeout = '5s'")

            actor = get_user_model().objects.get(pk=actor_id)

            barrier.wait(timeout=10)

            try:
                if operation == "approve":
                    result = decide_request(
                        coordinator=actor,
                        request_id=request_id,
                        action=Decision.Action.APPROVE,
                    )
                elif operation == "send":
                    offered = CourseSection.objects.get(
                        section_id="CSE101-F2026-1",
                    )
                    wanted = CourseSection.objects.get(
                        section_id="CSE102-F2026-1",
                    )

                    result = confirm_request(
                        requester=actor,
                        request_id=request_id,
                        requester_section_id=offered.pk,
                        partner_section_id=wanted.pk,
                        desired_course_id=wanted.course_id,
                        reason="Teaching interests.",
                    )
                elif operation == "cancel":
                    result = cancel_request(
                        requester=actor,
                        request_id=request_id,
                    )
                else:
                    raise ValueError(f"Unknown operation: {operation}")
            except ValidationError:
                return "REFUSED"

            return result.status
        finally:
            connections["default"].close()

    def race(self, actions):
        barrier = Barrier(len(actions))

        with ThreadPoolExecutor(max_workers=len(actions)) as executor:
            futures = [
                executor.submit(
                    self.run_action,
                    operation,
                    request_id,
                    actor_id,
                    barrier,
                )
                for operation, request_id, actor_id in actions
            ]

            return [future.result(timeout=20) for future in futures]

    def test_competing_approvals_swap_shared_sections_only_once(self):
        first = self.make_accepted_exchange()

        # Historical duplicates may exist from the older workflow.
        second = ExchangeRequest.objects.get(pk=first.pk)
        second.pk = None
        second.save()

        results = self.race([
            ("approve", first.pk, self.coordinator.pk),
            ("approve", second.pk, self.coordinator.pk),
        ])

        self.assertCountEqual(
            results,
            [RequestStatus.APPROVED, RequestStatus.CONFLICTED],
        )

        first.refresh_from_db()
        second.refresh_from_db()

        self.assertCountEqual(
            [first.status, second.status],
            [RequestStatus.APPROVED, RequestStatus.CONFLICTED],
        )
        self.assertEqual(Decision.objects.count(), 1)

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

    def test_approval_and_cancellation_have_one_terminal_outcome(self):
        exchange = self.make_accepted_exchange()

        results = self.race([
            ("approve", exchange.pk, self.coordinator.pk),
            ("cancel", exchange.pk, self.requester.pk),
        ])

        exchange.refresh_from_db()
        self.offered.refresh_from_db()
        self.wanted.refresh_from_db()

        self.assertEqual(results.count("REFUSED"), 1)
        self.assertIn(
            exchange.status,
            [RequestStatus.APPROVED, RequestStatus.CANCELLED],
        )
        self.assertEqual(
            exchange.history.filter(
                action__in=["REQUEST_APPROVED", "REQUEST_CANCELLED"],
            ).count(),
            1,
        )

        if exchange.status == RequestStatus.APPROVED:
            self.assertEqual(Decision.objects.count(), 1)
            self.assertEqual(
                self.offered.assigned_faculty_id,
                self.partner.pk,
            )
            self.assertEqual(
                self.wanted.assigned_faculty_id,
                self.requester.pk,
            )
            expected_version = 2
        else:
            self.assertFalse(Decision.objects.exists())
            self.assertEqual(
                self.offered.assigned_faculty_id,
                self.requester.pk,
            )
            self.assertEqual(
                self.wanted.assigned_faculty_id,
                self.partner.pk,
            )
            expected_version = 1

        self.assertEqual(
            self.offered.assignment_version,
            expected_version,
        )
        self.assertEqual(
            self.wanted.assignment_version,
            expected_version,
        )

    def test_concurrent_sends_for_same_course_allow_only_one_request(self):
        first = submit_request(
            requester=self.requester,
            original_text="First draft",
        )
        second = submit_request(
            requester=self.requester,
            original_text="Second draft",
        )

        results = self.race([
            ("send", first.pk, self.requester.pk),
            ("send", second.pk, self.requester.pk),
        ])

        self.assertCountEqual(
            results,
            [RequestStatus.AWAITING_PARTNER, "REFUSED"],
        )
        self.assertEqual(
            ExchangeRequest.objects.filter(
                status=RequestStatus.AWAITING_PARTNER,
            ).count(),
            1,
        )

    def test_concurrent_approvals_cannot_create_shared_faculty_overlap(self):
        second_partner = get_user_model().objects.create_user(
            username="second_partner",
        )
        second_partner.groups.add(Group.objects.get(name="Faculty"))

        second_current_course = Course.objects.create(
            code="CSE103",
            title="Data Structures",
        )
        second_desired_course = Course.objects.create(
            code="CSE104",
            title="Algorithms",
        )

        second_offered = CourseSection.objects.create(
            section_id="CSE103-F2026-1",
            course=second_current_course,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=self.requester,
            weekday=2,
            start_time=time(9),
            end_time=time(10, 30),
        )
        second_wanted = CourseSection.objects.create(
            section_id="CSE104-F2026-1",
            course=second_desired_course,
            section_number="1",
            semester="Fall 2026",
            assigned_faculty=second_partner,
            weekday=1,
            start_time=time(11),
            end_time=time(12, 30),
        )

        # Each proposed exchange is safe on its own. Approving both would
        # assign two Tuesday 11:00 classes to the same requester.
        first = self.make_accepted_exchange()
        second = self.make_accepted_exchange(
            offered=second_offered,
            wanted=second_wanted,
        )

        results = self.race([
            ("approve", first.pk, self.coordinator.pk),
            ("approve", second.pk, self.coordinator.pk),
        ])

        self.assertCountEqual(
            results,
            [RequestStatus.APPROVED, "REFUSED"],
        )

        first.refresh_from_db()
        second.refresh_from_db()

        self.assertCountEqual(
            [first.status, second.status],
            [RequestStatus.APPROVED, RequestStatus.PENDING_REVIEW],
        )
        self.assertEqual(Decision.objects.count(), 1)

        pairs = [
            (first, self.offered, self.wanted, self.partner),
            (second, second_offered, second_wanted, second_partner),
        ]

        for exchange, offered, wanted, partner in pairs:
            offered.refresh_from_db()
            wanted.refresh_from_db()

            if exchange.status == RequestStatus.APPROVED:
                self.assertEqual(offered.assigned_faculty_id, partner.pk)
                self.assertEqual(
                    wanted.assigned_faculty_id,
                    self.requester.pk,
                )
                self.assertEqual(offered.assignment_version, 2)
                self.assertEqual(wanted.assignment_version, 2)
            else:
                self.assertEqual(
                    offered.assigned_faculty_id,
                    self.requester.pk,
                )
                self.assertEqual(wanted.assigned_faculty_id, partner.pk)
                self.assertEqual(offered.assignment_version, 1)
                self.assertEqual(wanted.assignment_version, 1)

        self.assertEqual(
            CourseSection.objects.filter(
                assigned_faculty=self.requester,
                semester="Fall 2026",
                weekday=1,
                start_time=time(11),
            ).count(),
            1,
        )