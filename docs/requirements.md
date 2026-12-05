# Requirements: AI-Assisted Faculty Course Exchange Management

> Update: the first review changes supersede the manual lookup UI and single-course demo data. See [feedback_update.md](feedback_update.md) for the implemented workflow, migrations, credentials, and current test coverage.

**Status:** Planned prototype requirements; implementation and validation are pending.

**Baseline:** The simplified scope in `docs/project_plan.md`. This document defines behavior and acceptance criteria, not Python dependencies. Dependencies belong in `requirements.txt`.

## 1. Purpose

Provide a web application for exchanging assigned course sections between two faculty members. AI helps extract request details and draft a grounded coordinator review summary. Faculty confirm the exchange details, the selected partner consents, and a coordinator retains final approval authority.

The application must demonstrate an integrated retrieval-augmented generation (RAG) workflow, reproducible setup, explicit guardrails, and structured reliability evaluation for the CodePath project and the university final prototype.

## 2. Scope

### Included

- Faculty and coordinator accounts using synthetic records.
- At least 65 synthetic faculty, synthetic courses, and uniquely identified course sections.
- One selected partner and two assigned sections per exchange request.
- Plain-language submission, AI extraction, human confirmation/correction, and manual fallback.
- Deterministic partner lookup from current database assignments.
- Partner acceptance or decline, requester cancellation, and coordinator decisions.
- Source-linked AI summaries generated from retrieved review records.
- Conflict detection and atomic assignment swaps at approval time.
- Request status, in-app updates, and append-only history.

### Deferred

- Multiple simultaneous partner proposals for one request.
- Assignment reservations before approval.
- Email, push notifications, and delivery tracking.
- Automatic expiry and review-deadline escalation.
- Administrator configuration screens and detailed workload/eligibility calculations.
- Exchanges involving unassigned sections, initial timetable generation, and automatic partner negotiation.
- Production data, ERP integration, production deployment, and availability commitments.

## 3. Roles and permissions

Requester and partner are responsibilities of faculty in a specific request, not additional account roles.

| Action | Requester | Selected partner | Coordinator |
|---|---|---|---|
| Submit a faculty request | Yes | Yes, as requester of a separate request | No, unless also explicitly assigned faculty permissions |
| Confirm/correct a request and choose its partner | Own request, before sending | No | No |
| View a request and its relevant history | Own request | After being selected and sent the request | All requests |
| Accept or decline an exchange | No | Only while awaiting their response | No |
| Cancel an active request | Own request | No | No |
| Access coordinator dashboard and review summary | No | No | Yes |
| Approve or reject | No | No | Pending-review requests only |
| Change assignments through the exchange workflow | No | No | Only through successful approval |

Anonymous users cannot access application records or perform workflow actions. Candidate lookup exposes only the faculty and section information needed to select an exchange; it does not grant access to other faculty members' requests. Coordinator-only summaries and internal AI diagnostics remain restricted to the coordinator.

All checks must run on the server, including for direct requests to endpoints. Django setup administration is outside the business workflow and must not bypass exchange approval rules in ordinary operation.

## 4. Functional requirements

Identifiers prefixed `SFR` apply to this simplified prototype and do not replace or silently renumber the original report's FR identifiers.

| ID | Requirement | Acceptance criteria |
|---|---|---|
| SFR-01 | Authenticate users and enforce roles. | Seeded users can log in/out. Anonymous access is blocked. Faculty cannot invoke coordinator actions or access unrelated request records. |
| SFR-02 | Seed reproducible synthetic data. | A documented command creates at least 65 synthetic faculty, a coordinator, courses, and assigned sections. Repeating it does not duplicate records or overwrite an ongoing exchange silently. Any destructive reset must be explicit. |
| SFR-03 | Preserve original request text. | Nonempty submission creates a unique request in `SUBMITTED` with its requester and timestamp. Subsequent extraction, correction, and review leave the original text unchanged. Empty/whitespace-only submissions are refused. |
| SFR-04 | Extract candidate request fields with AI. | The application requests current course, desired course, and reason from the original text, labels the output as AI-generated, validates the response, and retains the candidate separately from confirmed data. Missing or ambiguous fields are flagged. |
| SFR-05 | Require requester confirmation and support manual entry. | The requester can correct extracted fields or enter them after an AI failure. The application cannot send the exchange to a partner without explicit confirmation and valid section selection. Corrections are recorded. A reason is required; AI must not invent one to fill a blank. |
| SFR-06 | Retrieve exchange candidates deterministically. | Lookup returns faculty currently assigned sections of the desired course in the applicable semester. Results match database records, exclude the requester, and exclude unassigned sections. An empty result is explained without fabricating a match. |
| SFR-07 | Select one exact bilateral exchange. | The requester selects their own assigned section, one different faculty member, and a different section currently assigned to that partner in the same semester. Submission stores expected owners and assignment versions, changes the state to `AWAITING_PARTNER`, and makes the exchange visible to the selected partner. Invalid selections are refused. |
| SFR-08 | Record partner consent. | Only the selected partner can accept or decline while the request is `AWAITING_PARTNER`. Acceptance records actor/time and moves to `PENDING_REVIEW`; decline moves to `DECLINED`. Neither response changes or reserves assignments. |
| SFR-09 | Show authorized dashboards and request status. | Faculty see their own requests and incoming selected-partner requests. Coordinators see requests for review and their current statuses. After an action and page reload, displayed state matches committed records; real-time updates are not required. |
| SFR-10 | Present complete simplified review context. | Coordinator review displays original text, confirmed fields, both faculty and exact section identifiers, recorded partner consent, current assignments, expected assignment versions, relevant history, and summary availability. Workload calculations are not required. |
| SFR-11 | Integrate retrieval-augmented summary generation. | Before generation, application logic retrieves the authorized request, confirmed fields, partner response, and current assignments. These records are passed as context to AI. A labeled, source-linked summary appears on the coordinator review page and uses this context; a standalone evaluation script does not satisfy this requirement. |
| SFR-12 | Record coordinator rejection. | Only a coordinator can reject a `PENDING_REVIEW` request. A nonempty human-entered reason is required. Rejection creates a decision and history event, moves to `REJECTED`, and leaves assignments unchanged. |
| SFR-13 | Approve and swap assignments atomically. | Only a coordinator can approve a `PENDING_REVIEW` request with recorded partner acceptance. In one transaction, lock the request and both assignment records, validate expected owners/versions, swap both assignments, increment their versions, store the approval decision and history, and set `APPROVED`. Either all changes commit or none do. |
| SFR-14 | Block stale or competing approvals. | Changed owners or versions prevent a swap and move the still-pending request to `CONFLICTED` with an explanation/history event. Competing approvals sharing a section cannot both succeed against the same expected version. Repeated approval cannot swap assignments again or create duplicate decisions. |
| SFR-15 | Allow requester cancellation before decision. | Only the requester can cancel an active request in `SUBMITTED`, `AWAITING_PARTNER`, or `PENDING_REVIEW`. Cancellation records actor/time and moves to `CANCELLED` without changing assignments. A cancelled request cannot receive a partner response or coordinator decision. |
| SFR-16 | Preserve attributable history and AI artifacts. | Submission, confirmed corrections, selection, responses, transitions, cancellation, decisions, conflict outcomes, and AI attempts are attributable and timestamped. AI artifacts retain source references and model/prompt versions. Ordinary application users cannot edit or delete history. |

## 5. Workflow and business rules

### State definitions

| Stored state | User-facing label | Meaning |
|---|---|---|
| SUBMITTED | Submitted | Original saved; confirmation and partner selection have not been completed. |
| AWAITING_PARTNER | Awaiting partner | Confirmed exchange sent to the one selected partner. |
| PENDING_REVIEW | Pending review | Partner accepted; coordinator decision is pending. |
| DECLINED | Declined | Partner declined. |
| APPROVED | Approved | Approval and both assignment changes committed. |
| REJECTED | Rejected | Coordinator rejected with a reason. |
| CONFLICTED | Conflicted | Assignment mismatch prevented the proposed exchange. |
| CANCELLED | Cancelled | Requester cancelled while active. |

### Allowed transitions

| From | To | Trigger and authorized actor |
|---|---|---|
| SUBMITTED | AWAITING_PARTNER | Requester confirms fields and selects a valid partner and sections. |
| SUBMITTED | CANCELLED | Requester cancels. |
| AWAITING_PARTNER | PENDING_REVIEW | Selected partner accepts the exact exchange. |
| AWAITING_PARTNER | DECLINED | Selected partner declines. |
| AWAITING_PARTNER | CANCELLED | Requester cancels. |
| PENDING_REVIEW | APPROVED | Coordinator approves after successful locked validation and swap. |
| PENDING_REVIEW | REJECTED | Coordinator rejects with a reason. |
| PENDING_REVIEW | CONFLICTED | An authorized approval attempt detects changed assignments. |
| PENDING_REVIEW | CANCELLED | Requester cancels before a decision commits. |

Extraction and corrections in `SUBMITTED` do not change the state. In this document, sending the request means the transition to `AWAITING_PARTNER`; it is distinct from initially saving the original text. After sending, confirmed exchange details, sections, and partner are frozen. A different exchange requires a new request and new consent.

All other transitions must be rejected without changing assignments. `DECLINED`, `APPROVED`, `REJECTED`, `CONFLICTED`, and `CANCELLED` are terminal. There is no reopening or automatic resubmission.

### Transaction and concurrency rules

- There are no reservations: multiple pending requests may reference a section.
- Every assignment change increases a version counter. Matching faculty identifiers alone is insufficient if assignments changed away and back.
- Selection validates current records; approval independently revalidates them.
- Lock the request and the affected section records, using a consistent section-lock order to reduce deadlocks.
- Coordinate approval, rejection, and cancellation through the same request-level transaction guards. If these actions race, only one valid terminal outcome may commit.
- Approval must not call an external AI service while database locks are held.
- Rollback on a database failure must leave no partial swap, approval decision, or success history event. A technical failure is not automatically a business conflict; leave the request pending and report failure safely.
- A partner response never authorizes an assignment write. AI output never authorizes any workflow action.

## 6. AI requirements and failure behavior

| ID | Requirement | Acceptance criteria |
|---|---|---|
| AIR-01 | Keep AI authority bounded. | The adapter receives minimized task data and has no database credentials, workflow tools, or approval capability. Candidate text cannot execute actions. Treat instructions embedded in user text or retrieved records as data, not application commands. |
| AIR-02 | Validate structured extraction. | Reject malformed responses, incorrect field types, and unusable outputs. Missing facts remain missing and require correction; candidate course names are resolved against database records by the application and confirmed by the requester. |
| AIR-03 | Ground summaries in authorized sources. | Each factual statement cites at least one supplied record identifier. Unknown identifiers cause validation failure. References are resolvable to the authorized source details in the review screen. Unsupported content is evaluated semantically as well as by identifier checks. |
| AIR-04 | Label and version AI artifacts. | Extraction and summaries are labeled as AI-generated. Store provider/model and prompt version identifiers, source snapshot/version references, timestamps, and validation/failure status. Stub outputs are explicitly labeled as simulated. |
| AIR-05 | Handle unavailable or slow AI safely. | Use a 10-second AI-call timeout. Timeout, provider failure, invalid format, or invalid citations produce a visible message. Extraction offers manual entry; review still displays authoritative records and permits a human decision without a usable summary. No silent acceptance of invalid output. |
| AIR-06 | Prevent stale summary reliance. | A summary is tied to its source snapshot. On review, source-version changes mark an older summary as stale or unavailable and allow regeneration. Approval always checks current assignments independently, even if the displayed summary was valid when generated. |
| AIR-07 | Support replaceable provider and stub. | The same application services work with a configured real provider or deterministic stub. Automated workflow tests require no live API access. The final AI demonstration identifies the real provider/model used; a stub alone does not demonstrate real generation. |

A summary is optional assistance for a human decision, not a verdict. It must not invent workload limits, eligibility policies, or reasons for an approval/rejection.

## 7. Non-functional requirements

| ID | Requirement | Acceptance criteria |
|---|---|---|
| SNFR-01 | Reproducible Windows setup | README states the tested Python/PostgreSQL versions, virtual environment setup, dependency installation, environment configuration, migrations, seed command, run command, and test command. A clean setup can follow those steps without undocumented prerequisites. |
| SNFR-02 | Controlled dependencies and secrets | Pin compatible dependencies. Supply placeholder configuration in `.env.example`. Exclude actual credentials, `.env`, virtual environments, and generated logs from Git. Logs and user-visible errors do not expose secrets. |
| SNFR-03 | Application security | Use Django authentication, server-side authorization, CSRF protection for state-changing forms, and escaped rendering of user/AI text. GET requests do not alter exchange state or assignments. Ordinary faculty have no direct assignment-edit capability. |
| SNFR-04 | Data integrity | Enforce referential integrity and state/decision constraints with database safeguards plus service validation. Approved requests have exactly one committed approval and two consistent assignment updates; other outcomes have none. |
| SNFR-05 | Accessible, understandable interface | Pages have labeled inputs, readable states, clear validation errors, and a visible distinction between AI candidates and confirmed data. Coordinator review exposes sources and decision controls without requiring users to inspect logs. |
| SNFR-06 | Maintainable implementation | Keep views, forms, permissions, workflow services, retrieval, AI adapters, and tests in the planned modules. Business rules are enforced by shared services rather than duplicated only in templates. |
| SNFR-07 | Traceable operation | Record application actions and AI errors with request identifiers, actors where applicable, and timestamps. History can reconstruct each request. Append-only applies to normal application permissions; tamper-proof infrastructure against database administrators is outside scope. |
| SNFR-08 | Synthetic-data privacy | All seeded records and evaluation examples are synthetic. Send only the records/fields required for extraction or summary generation to the provider, never passwords or unrelated requests. |

The original report's 65-concurrent-user latency, availability, and exact-screen-size targets are not release gates for this simplified prototype. Report any measurements honestly; do not claim untested performance or production readiness.

## 8. Required stored information

| Record | Required information |
|---|---|
| User | Authentication identity and explicit faculty/coordinator role membership. |
| Course | Stable course identifier and title. |
| Course section | Unique section identifier, course, semester, assigned faculty, and assignment version. |
| Exchange request | Requester, immutable original text, extracted/confirmed fields, selected partner, both exact sections, expected owners/versions, partner response actor/time, current state, and timestamps. |
| Decision | Request, coordinator, action, rejection reason when applicable, and timestamp. Enforce at most one final coordinator decision per request. |
| History event | Request identifier, actor/system identity, action, prior/new states, relevant changes, and timestamp. |
| AI artifact | Request, task type, candidate content, source IDs/snapshot references, provider/model and prompt versions, timestamp, and success/failure status. |

Store all timestamps consistently and display them with a clear timezone. No separate proposal, reservation, delivery-notification, or configurable-semester record is required for this version.

## 9. Testing and evaluation

### Required deterministic checks

| Test area | Required evidence | Planned file |
|---|---|---|
| Permissions | Denied anonymous actions, unrelated-record access, faculty coordinator calls, and responses from the wrong partner. | `tests/test_permissions.py` |
| Requests and lookup | Original preservation, manual correction, ambiguous/no-match cases, invalid selections, and exact section matching. | `tests/test_requests.py` |
| Workflow and history | Valid/invalid transitions, consent, cancellation, frozen sent details, terminal states, and attributable history. | `tests/test_workflow.py` |
| Decisions and concurrency | Approval/rejection, required reason, rollback, stale owners/versions, repeated approval, competing approvals, and cancellation/decision races. Use PostgreSQL and real separate database connections for concurrency tests. | `tests/test_decisions.py` |
| AI integration | Valid/invalid schemas and citations, provider failure, timeout, prompt-like input, source changes, fallback, and stub substitution. | `tests/test_ai.py` |
| End-to-end behavior | Faculty submission through partner acceptance and coordinator approval; also demonstrate decline/rejection and AI failure paths. | `tests/test_end_to_end.py` |

All defined deterministic tests must pass before declaring the corresponding feature complete. Record concurrency scenario counts and outcomes. SQLite-only testing does not verify PostgreSQL locking behavior. No unexecuted test is reported as passed.

### AI evaluation targets

Retain the project plan's evaluation targets where feasible. These are planned targets, not claims of achieved accuracy.

| Evaluation | Dataset and measure | Target/reporting rule |
|---|---|---|
| Extraction | At least 50 synthetic requests with expected current-course, desired-course, and reason fields. Include incomplete, ambiguous, noisy, and adversarial examples. | Target at least 90% field agreement; report correct evaluated fields divided by all evaluated fields. Count required missing/invalid output as incorrect. Document course normalization and reason-equivalence scoring before evaluation. Report failure/refusal rates separately. |
| Summary grounding | At least 20 synthetic review contexts with expected facts and source identifiers. Inspect each factual statement and cited evidence. | Target 100% statement support and source linkage among generated summaries. Report unsupported/uncited statements and generation failures; a failed or empty output is not counted as a successful grounded summary. |
| Repeatability | Repeat a documented subset with identical input, prompt, model, and generation settings. | Report changes in extracted fields, factual claims, and source linkage; identical prose is not required. |

Run evaluation through the same AI services used by the application. Record provider/model, prompt versions, settings, case counts, metrics, representative failures, and limitations in `evaluation/results.md`. Re-run affected cases after prompt, model, schema, or retrieval changes. A missed AI target must be documented and addressed or explicitly reported as a remaining limitation; it must not be hidden by a successful stub test.

## 10. File responsibility mapping

| Responsibility | Planned files |
|---|---|
| Configuration | `config/settings.py`, `config/urls.py`, `requirements.txt`, `.env.example`, `.gitignore` |
| Data, roles, forms, and routing | `exchange/models.py`, `exchange/permissions.py`, `exchange/forms.py`, `exchange/states.py`, `exchange/views.py`, `exchange/urls.py` |
| Synthetic setup | `exchange/management/commands/seed_demo.py` |
| Workflow | `exchange/services/requests.py`, `exchange/services/lookup.py`, `exchange/services/responses.py`, `exchange/services/decisions.py`, `exchange/services/history.py` |
| AI | `exchange/ai/adapter.py`, `exchange/ai/provider.py`, `exchange/ai/stub.py`, `exchange/ai/schemas.py`, `exchange/ai/services.py`, `exchange/ai/prompts/extraction.txt`, `exchange/ai/prompts/summary.txt` |
| Faculty interface | `templates/base.html`, `templates/registration/login.html`, `templates/exchange/index.html`, `templates/exchange/request_form.html`, `templates/exchange/confirm_request.html`, `templates/exchange/request_detail.html` |
| Coordinator interface and shared styling | `templates/exchange/coordinator_dashboard.html`, `templates/exchange/review.html`, `templates/403.html`, `templates/404.html`, `static/css/styles.css` |
| AI evaluation | `evaluation/extraction_cases.json`, `evaluation/summary_cases.json`, `evaluation/evaluate_ai.py`, `evaluation/results.md` |
| Documentation | `README.md`, `model_card.md`, `ai_interactions.md`, `docs/project_plan.md`, `docs/requirements.md`, `docs/test_plan.md`, `docs/presentation.md` |
| Architecture | `diagrams/architecture.mmd`; optional exported `assets/architecture.png` |

The full scaffold, generated Django files, migration folders, and package initializers are listed in the project plan. A license will be added after selecting the open-source terms.

## 11. Changes from the original solution design

This table provides scope traceability, not a claim that the original requirements are fully satisfied.

| Original requirements | Simplified treatment |
|---|---|
| FR-01, FR-02, FR-03, FR-08, FR-09, FR-10, FR-11, FR-12, FR-13, FR-14, FR-20 | Core intent retained through submission, extraction, lookup, summary, decisions, consistent updates, history, correction, status, and cancellation. |
| FR-04, FR-05 | One selected partner receives an in-app request; no multiple-proposal negotiation or selection among accepted proposals. |
| FR-06 | Replaced by the explicit simplified state machine in this document. |
| FR-07 | Review includes the records needed for this prototype; detailed loads and eligibility flags are deferred. |
| FR-15, FR-16 | Unassigned-section handling and administrator configuration are deferred. |
| FR-17 | Reservations are removed. Locked validation at approval time prevents inconsistent assignment updates, while competing requests can remain pending. |
| FR-18 | In-app status/outcome visibility and recorded events replace external notification delivery. |
| FR-19 | Automated proposal expiry is deferred. |
| Original NFR targets | Human authority, audit, authorization, privacy, AI labeling/fallback, modularity, and consistency remain design priorities. Performance, availability, reservation-specific tests, and detailed usability targets require revised scope or separate evidence. |

The university final report must describe these changes rather than present this prototype as full compliance with the original report. CodePath's permission to start a new project instead of extending an earlier one remains outside the application's technical requirements and should not be assumed from university approval.

## 12. Prototype completion criteria

- The documented Windows setup reproduces the application with PostgreSQL and synthetic records.
- The main submission-to-approved-swap workflow works, with partner consent and coordinator authority enforced.
- Decline, rejection, cancellation, stale assignments, unauthorized access, and AI failure paths are demonstrated and tested.
- Extraction and database-grounded summary generation are integrated into the main application, with a real-provider demonstration and explicit stub mode.
- Required deterministic checks pass; AI evaluation results and limitations are recorded against the targets above.
- Architecture Mermaid source, setup instructions, model documentation, test evidence, and scope changes are available in the repository.
- No deferred or unmeasured original requirement is claimed as completed.

Implement incrementally according to `docs/project_plan.md`. Requirements are agreed implementation targets; mark completion only after collecting evidence.
