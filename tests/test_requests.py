"""Tests for request submission, ownership, cancellation, and history."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from exchange.models import ExchangeRequest
from exchange.services.requests import cancel_request, submit_request
from exchange.states import RequestStatus


class RequestServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        faculty_group = Group.objects.create(name="Faculty")

        cls.requester = User.objects.create_user(username="requester")
        cls.other_faculty = User.objects.create_user(username="other")
        cls.outsider = User.objects.create_user(username="outsider")

        cls.requester.groups.add(faculty_group)
        cls.other_faculty.groups.add(faculty_group)

    def make_request(self):
        return submit_request(
            requester=self.requester,
            original_text="I want to exchange CSE101 for CSE102.",
        )

    def test_submission_preserves_exact_original_and_history(self):
        original = "  Please exchange my CSE101 section for CSE102.\n"

        exchange = submit_request(
            requester=self.requester,
            original_text=original,
        )
        exchange.refresh_from_db()

        self.assertEqual(exchange.original_text, original)
        self.assertEqual(exchange.status, RequestStatus.SUBMITTED)
        self.assertEqual(exchange.requester_id, self.requester.pk)

        event = exchange.history.get()
        self.assertEqual(event.action, "REQUEST_SUBMITTED")
        self.assertEqual(event.actor_id, self.requester.pk)
        self.assertEqual(event.new_state, RequestStatus.SUBMITTED)

    def test_blank_submission_creates_no_request(self):
        with self.assertRaises(ValidationError):
            submit_request(
                requester=self.requester,
                original_text=" \n ",
            )

        self.assertFalse(ExchangeRequest.objects.exists())

    def test_nonfaculty_cannot_submit(self):
        with self.assertRaises(PermissionDenied):
            submit_request(
                requester=self.outsider,
                original_text="Exchange my course.",
            )

        self.assertFalse(ExchangeRequest.objects.exists())

    def test_anonymous_user_cannot_submit(self):
        with self.assertRaises(PermissionDenied):
            submit_request(
                requester=AnonymousUser(),
                original_text="Exchange my course.",
            )

    def test_owner_can_cancel_and_history_is_preserved(self):
        exchange = self.make_request()

        cancel_request(
            requester=self.requester,
            request_id=exchange.pk,
        )
        exchange.refresh_from_db()

        self.assertEqual(exchange.status, RequestStatus.CANCELLED)
        self.assertEqual(exchange.history.count(), 2)

        event = exchange.history.latest("pk")
        self.assertEqual(event.previous_state, RequestStatus.SUBMITTED)
        self.assertEqual(event.new_state, RequestStatus.CANCELLED)
        self.assertEqual(event.actor_id, self.requester.pk)

    def test_other_faculty_cannot_cancel(self):
        exchange = self.make_request()

        with self.assertRaises(PermissionDenied):
            cancel_request(
                requester=self.other_faculty,
                request_id=exchange.pk,
            )

        exchange.refresh_from_db()
        self.assertEqual(exchange.status, RequestStatus.SUBMITTED)
        self.assertEqual(exchange.history.count(), 1)

    def test_cancelled_request_cannot_be_cancelled_again(self):
        exchange = self.make_request()

        cancel_request(
            requester=self.requester,
            request_id=exchange.pk,
        )

        with self.assertRaises(ValidationError):
            cancel_request(
                requester=self.requester,
                request_id=exchange.pk,
            )

        self.assertEqual(exchange.history.count(), 2)