"""Exchange states and permitted lifecycle transitions."""

from django.db import models


class RequestStatus(models.TextChoices):
    SUBMITTED = "SUBMITTED", "Submitted"
    AWAITING_PARTNER = "AWAITING_PARTNER", "Awaiting partner"
    PENDING_REVIEW = "PENDING_REVIEW", "Pending review"
    DECLINED = "DECLINED", "Declined"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    CONFLICTED = "CONFLICTED", "Conflicted"
    CANCELLED = "CANCELLED", "Cancelled"


class PartnerResponse(models.TextChoices):
    WAITING = "WAITING", "Waiting"
    ACCEPTED = "ACCEPTED", "Accepted"
    DECLINED = "DECLINED", "Declined"


ALLOWED_TRANSITIONS = {
    RequestStatus.SUBMITTED: frozenset({
        RequestStatus.AWAITING_PARTNER,
        RequestStatus.CANCELLED,
    }),
    RequestStatus.AWAITING_PARTNER: frozenset({
        RequestStatus.PENDING_REVIEW,
        RequestStatus.DECLINED,
        RequestStatus.CANCELLED,
    }),
    RequestStatus.PENDING_REVIEW: frozenset({
        RequestStatus.APPROVED,
        RequestStatus.REJECTED,
        RequestStatus.CONFLICTED,
        RequestStatus.CANCELLED,
    }),
    RequestStatus.DECLINED: frozenset(),
    RequestStatus.APPROVED: frozenset(),
    RequestStatus.REJECTED: frozenset(),
    RequestStatus.CONFLICTED: frozenset(),
    RequestStatus.CANCELLED: frozenset(),
}