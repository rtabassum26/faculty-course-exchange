# AI-Assisted Faculty Course Exchange Management

> Update: the first review changes supersede the manual lookup UI and single-course demo data. See [feedback_update.md](feedback_update.md) for the implemented workflow, migrations, credentials, and current test coverage.

## Purpose

Build a small web application that helps faculty request a course exchange after teaching assignments have been published. Faculty describe their request, confirm AI-extracted details, select an exchange partner, and track the request. The partner responds, and a coordinator makes the final decision using current records and an AI-generated review summary.

This document describes the proposed simplified implementation and its files. It contains no implementation code. The features described here are planned, not already implemented.

## Prototype scope

- Two user roles: faculty and coordinator.
- Synthetic faculty accounts, courses, sections, and teaching assignments.
- One selected partner per request, rather than proposals to multiple partners.
- AI extraction with requester confirmation or correction.
- Database-based partner discovery.
- Partner acceptance or decline inside the application.
- A source-linked AI summary on the coordinator review screen.
- Coordinator approval or rejection, with a mandatory rejection reason.
- Transactional assignment swaps after checking that assignments have not changed.
- Request status and an append-only event history.
- In-app updates, with no email delivery requirement.

The seed dataset should include at least 65 synthetic faculty to preserve the original report's dataset target. A smaller subset can be used in a demonstration.

## Main workflow

1. A faculty member logs in and submits a plain-language request.
2. The application preserves the original request and asks the AI to extract the current course, desired course, and reason.
3. The requester confirms or corrects those details. If AI extraction fails, manual entry remains available.
4. The application resolves course descriptions to authoritative section records and retrieves faculty teaching the desired course.
5. The requester selects one partner and the specific sections to exchange.
6. The partner accepts or declines the exact proposed exchange.
7. After acceptance, the application retrieves confirmed request fields, the partner response, and current assignment records. AI uses those records to draft a source-linked review summary.
8. The coordinator reviews the original records and summary, then approves or rejects the request.
9. On approval, the application checks the expected owners and assignment versions, swaps both assignments in one database transaction, and records the decision and history.
10. Both faculty members can view the outcome and relevant history.

## AI features and boundaries

### Request extraction

AI produces candidate fields from the original request. Outputs are visibly labeled, validated, and reviewed by the requester. Ambiguous courses require human selection of the correct section. AI never determines an authoritative section assignment.

### Retrieval-augmented coordinator summary

The application retrieves authorized records from the database before requesting a summary. The generated summary must use those records and cite their record identifiers. This is structured retrieval; a vector database is not required.

The summary is integrated into coordinator review. It should explain the requested exchange, the supplied reason, partner consent, and relevant assignment facts. It must not invent eligibility rules, recommend an unsupported decision, or replace coordinator judgment.

### Reliability and guardrails

- Preserve the original request and confirmed corrections.
- Enforce role and request-level access checks on the server.
- Validate AI output format and cited source identifiers.
- Keep original records visible when summary generation fails.
- Log AI attempts, failures, model/prompt versions, and workflow actions without logging credentials.
- Do not hold database locks while calling AI.
- Keep the AI adapter replaceable with a deterministic stub for development and tests.
- A valid citation identifier alone does not prove factual support; evaluate whether summary statements are supported by their cited records.

## Simplified request states

| State | Meaning |
|---|---|
| Submitted | Original request saved; extraction and requester confirmation are incomplete. |
| Awaiting partner | Requester confirmed the details and selected one partner. |
| Pending review | Partner accepted; coordinator decision is pending. |
| Declined | Partner declined the proposed exchange. |
| Approved | Coordinator approved and both assignment changes committed successfully. |
| Rejected | Coordinator rejected with a recorded reason. |
| Conflicted | Current assignments no longer match the proposed exchange; approval is blocked. |
| Cancelled | Requester cancelled before a coordinator decision. |

Each transition must be checked and logged. Changes to the selected sections or partner after submission require a new request and new partner consent. Cancellation is allowed while a request is active and undecided.

## Conflict handling without reservations

Partner acceptance does not reserve either section. Multiple pending requests may reference the same section. During approval, lock both affected assignment records in a consistent order and recheck their expected owners and versions. Only a valid exchange may commit. A competing or stale request must be blocked and recorded as conflicted. Repeated approval must never swap assignments a second time.

## Proposed implementation approach

Use Python, Django, PostgreSQL, and server-rendered HTML templates. To keep the prototype manageable, use one main Django application with separate service files for workflow, lookup, decisions, history, and AI assistance. Use Django's built-in authentication, with explicit faculty/coordinator permissions and request-level visibility checks.

This consolidates the larger multi-application structure proposed earlier. Files can be split further when implementation complexity justifies it.

## File structure by responsibility

All locations are relative to the repository root. The main application folder is `exchange`. File names are listed without implementation code. Django-generated package initializer files and migration files will also be present.

### Project setup and configuration

| Location | File name | Purpose |
|---|---|---|
| Root | manage.py | Entry point for application management commands. |
| Root | requirements.txt | Pinned Python dependencies after compatibility checks. |
| Root | .env.example | Placeholder settings for database access, application configuration, and AI access. |
| Root, local only | .env | Actual local settings and secrets; excluded from Git. |
| Root | .gitignore | Exclude secrets, virtual environments, generated files, and local logs. |
| config | settings.py | Django settings, database connection, templates, logging, and AI configuration. |
| config | urls.py | Main application routes. |
| config | wsgi.py | Standard Django server entry point. |
| config | asgi.py | Django asynchronous server entry point generated during setup. |

### Data and application entry points

| Location | File name | Purpose |
|---|---|---|
| exchange | apps.py | Register the main Django application. |
| exchange | models.py | Define courses, sections, requests, decisions, history, and AI artifacts. |
| exchange | forms.py | Validate request entry, corrections, partner selection, responses, and decisions. |
| exchange | views.py | Handle browser requests and call the appropriate services. |
| exchange | urls.py | Map application URLs to views. |
| exchange | permissions.py | Enforce roles, ownership, partner visibility, and coordinator access. |
| exchange | states.py | Define request states and valid transitions. |
| exchange | admin.py | Register synthetic data models for local setup and inspection; this is not a custom administrator dashboard. |
| exchange/management/commands | seed_demo.py | Create synthetic users, roles, courses, sections, and reproducible demo records. |

### Business logic

| Location | File name | Purpose |
|---|---|---|
| exchange/services | requests.py | Preserve original requests, save confirmed fields, select partners, and cancel requests. |
| exchange/services | lookup.py | Retrieve candidates, exact sections, request details, and authorized review context. |
| exchange/services | responses.py | Record the selected partner's acceptance or decline. |
| exchange/services | decisions.py | Authorize coordinator decisions, detect conflicts, and atomically update assignments. |
| exchange/services | history.py | Append attributable workflow events and retrieve authorized history. |

### AI integration

| Location | File name | Purpose |
|---|---|---|
| exchange/ai | adapter.py | Define the interface for extraction and summary generation. |
| exchange/ai | provider.py | Call the selected AI provider using configuration, timeouts, and error handling. |
| exchange/ai | stub.py | Return predictable candidate outputs for offline development and testing. |
| exchange/ai | schemas.py | Validate structured fields, source references, and AI response format. |
| exchange/ai | services.py | Coordinate extraction, retrieve summary context, validate outputs, and record AI artifacts. |
| exchange/ai/prompts | extraction.txt | Version-controlled instructions for extracting request fields. |
| exchange/ai/prompts | summary.txt | Version-controlled instructions for drafting summaries grounded in supplied records. |

### User interface

| Location | File name | Purpose |
|---|---|---|
| templates | base.html | Shared navigation, page structure, and status messages. |
| templates/registration | login.html | Sign-in screen for seeded accounts. |
| templates/exchange | index.html | Faculty dashboard with submitted requests and requests awaiting their response. |
| templates/exchange | request_form.html | Plain-language request submission. |
| templates/exchange | confirm_request.html | Review or correct extracted fields and select an exact partner exchange. |
| templates/exchange | request_detail.html | Show request details, partner response controls, cancellation, status, and history. |
| templates/exchange | coordinator_dashboard.html | List requests awaiting coordinator review and their current statuses. |
| templates/exchange | review.html | Present source records, labeled AI summary, and approve/reject controls. |
| templates | 403.html | Explain denied access without exposing protected information. |
| templates | 404.html | Explain that the requested page or record is unavailable. |
| static/css | styles.css | Shared application styling. |

Start with ordinary HTML forms and server-rendered pages. Add a JavaScript file only if a specific interaction requires it.

### Testing and evaluation

| Location | File name | Purpose |
|---|---|---|
| tests | test_permissions.py | Verify role restrictions and request-level data access. |
| tests | test_requests.py | Verify original preservation, corrections, candidate lookup, and partner selection. |
| tests | test_workflow.py | Verify transitions, partner responses, cancellation, and history. |
| tests | test_decisions.py | Verify approved-only swaps, rejection reasons, rollback, repeated decisions, and competing approvals on PostgreSQL. |
| tests | test_ai.py | Verify schemas, timeout/failure handling, manual fallback, and stub substitution. |
| tests | test_end_to_end.py | Verify the complete faculty-to-coordinator workflow. |
| evaluation | extraction_cases.json | Synthetic request texts with expected extracted fields. |
| evaluation | summary_cases.json | Synthetic review contexts with supported facts and source references. |
| evaluation | evaluate_ai.py | Run structured extraction and summary reliability experiments using the application's AI services. |
| evaluation | results.md | Record actual measurements, observed failures, and limitations after evaluation. |

Evaluation supplements the application guardrails. It is not a replacement for integrating retrieval and AI summaries into the main review workflow. Retain the original report's targets of at least 50 extraction cases and 20 evaluated summaries where feasible, and distinguish targets from measured results.

### Documentation and CodePath deliverables

| Location | File name | Purpose |
|---|---|---|
| Root | README.md | Project description, Windows setup, database configuration, seed command, run instructions, AI setup, and demo workflow. |
| Root | LICENSE | Open-source terms, added once the license is selected. |
| Root | model_card.md | AI purpose, provider/model details, data boundaries, evaluation results, and limitations. |
| Root | ai_interactions.md | Record development assistance, suggestions reviewed, and verification performed. |
| docs | project_plan.md | Store this simplified scope and file structure in the repository. |
| docs | requirements.md | Track simplified requirements, acceptance criteria, and changes from the original report. |
| docs | test_plan.md | Describe test scenarios, reliability experiments, and evidence. |
| docs | presentation.md | Outline the problem, design, demonstration, results, and limitations; adapt to later presentation instructions. |
| diagrams | architecture.mmd | Required editable Mermaid source for the architecture diagram. |
| assets | architecture.png | Optional exported architecture image for the README, created from the Mermaid source. |

These documentation names are proposed conventions. The Mermaid source and assets folders follow the CodePath instructions already supplied; adjust other deliverables when later phases specify exact requirements.

## Required data records

| Record | Main information |
|---|---|
| User | Django authentication identity and role permissions. |
| Course | Course identifier and title. |
| Course section | Unique section identifier, semester, assigned faculty, and assignment version. |
| Exchange request | Original text, extracted/confirmed fields, requester, selected partner, both section references, expected assignment versions, partner response, state, and timestamps. |
| Decision | Request, coordinator, action, rejection reason when applicable, and timestamp. |
| History event | Request, actor, action, previous/new states, and timestamp. |
| AI artifact | Request, output type, candidate content, source references, model/prompt versions, and success/failure details. |

One selected partner allows the partner response to live on the exchange request. Separate proposal, reservation, notification-delivery, and semester-configuration tables are outside this prototype.

## Deferred features and report changes

- Multiple proposals and competing partner responses.
- Reservations while awaiting coordinator review.
- Email notifications and delivery tracking.
- Automated expiry and deadline escalation.
- Administrator configuration screens.
- Detailed workload and eligibility calculations.
- Unassigned-section reassignment workflows; this version handles bilateral swaps of assigned sections.
- Production records, ERP integration, and production availability commitments.

The simplified version changes requirements in the original solution design. Update the university final report and requirement traceability to reflect the implementation. Do not claim reservation, expiry, email, load-screen, or production-performance targets have been met when they were deferred or unmeasured.

## Incremental build order

1. Initialize the repository, environment, Django configuration, PostgreSQL connection, and documentation folders.
2. Add authentication, roles, data models, migrations, and synthetic seed data.
3. Implement submission, original preservation, manual confirmation, and history.
4. Add database partner lookup, selection, partner response, and cancellation.
5. Implement coordinator review, decisions, conflict checks, and transactional assignment swaps.
6. Integrate AI extraction and grounded summaries, first with the stub and then with a configured provider.
7. Complete workflow tests, AI evaluation, interface polish, and reproducibility checks.
8. Finalize documentation, the architecture diagram, demonstration, and presentation materials.

Create each file when its feature is implemented. The next concrete task is the project foundation; this plan does not require generating all files at once.
