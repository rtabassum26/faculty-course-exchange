# Feedback update: AI-led intake, schedules, and notifications

This update implements the first eight review items. It supersedes the earlier manual partner-lookup interface described in the baseline plan. Historical evaluation results remain evidence for the earlier version; the updated automated suite has 123 tests.

## Changes

| Review item | Implemented behavior |
|---|---|
| Separate passwords | Each newly seeded account receives a different randomly generated password. Existing demo accounts can be rotated explicitly. Authenticated users can change their own password. |
| Navigation placement | New exchange request, Exchange requests, and Notifications are navigation links. |
| Scheduled classes | Sections have a weekday, start time, and end time; dashboards and partner rows display the weekly meeting. |
| Six courses | The demo seed command fills each faculty's Fall 2026 assignments to at least six distinct courses, preserving existing owners and versions. |
| Separate requests page | Sent/incoming requests are listed on their own page; the dashboard focuses on assignments and activity counts. |
| Highlighted notifications | Private unread badges highlight new partner activity and final outcomes. Approved/rejected decisions notify both faculty in the same transaction. Existing decisions are backfilled by migration. |
| AI-led submission | The intake button saves the original, calls extraction once, resolves course records, and displays matching faculty. One row's Send request action selects that faculty only. |
| Remove repeated entry | Routine requests have no original-text segment or manual Find partners form. Extracted fields appear vertically. Missing/ambiguous fields have a focused correction path. |

## Workflow

1. Enter the current course, desired course, and reason in ordinary text.
2. Select **Extract request details with AI**.
3. Review the three extracted fields and automatically retrieved faculty rows.
4. Select **Send request** on exactly one row. This is the human confirmation step.
5. The selected faculty sees the request and an unread notification.
6. Acceptance moves it to coordinator review. The coordinator retains approval/rejection authority.
7. Final outcomes appear in participant notifications; approval still swaps assignments atomically.

Course resolution uses exact, case-insensitive codes or normalized exact titles. It does not guess among similar titles. If a faculty member teaches multiple sections of the offered course, they must clarify which section. This exception avoids silently choosing the wrong semester or section.

## Active-request rule

A requester cannot send another exchange for the same offered course in the same semester while an earlier request is Awaiting partner or Pending review. The rule applies across separate drafts and different partners. A PostgreSQL requester-row lock serializes concurrent sends. Existing section/version checks still protect final approval.

A partner decline, coordinator rejection, cancellation, or conflict closes the old attempt and permits a new request where the faculty still owns the offered section. Multiple drafts may exist, but only one can be sent for the course while an earlier attempt is active. Existing duplicate requests from before this update are preserved; close them through the normal workflow.

## Data and credentials

- Migration 0004 adds nullable schedules, draft corrections, and notifications without deleting assignments or history.
- Migration 0005 creates private notifications for existing approved/rejected decisions.
- `seed_demo` adds missing courses/schedules without resetting assignment owners or version counters.
- `seed_demo --rotate-passwords` explicitly replaces passwords for the 66 known synthetic accounts and saves them in local `demo_credentials.csv`. The file is ignored by Git and must remain private.
- Plaintext demo passwords exist only in that local handoff file; database passwords use Django's password hashing. Normal users can use Change password afterward. The local handoff file is not automatically updated when a user changes their password.
- Each section currently supports one weekly meeting. This change displays schedules; it does not add automatic timetable conflict resolution.

## Validation

All 123 automated tests passed on Python 3.12, Django 5.2.19, and PostgreSQL 16.2 in the implementation workspace. The user's target remains Windows, Python 3.13.7, and PostgreSQL 17; rerun the included suite there after applying the update.

The suite includes new checks for automatic extraction on submission, exact course resolution, one-partner sends, ambiguous/missing-field correction, duplicate-request blocking, concurrent sends, schedule constraints, private notifications and read actions, historical notification backfill, six-course seed upgrades, distinct credentials, and password changes. Existing approval, rollback, authorization, summary, and concurrency checks remain.

AI calls in automated tests are mocked; this update does not claim a new live-model accuracy study. The earlier real extraction and summary pilot is retained in `evaluation/results.md`. Review the appearance in the Windows browser and run a live request with the existing local key before the next commit.
