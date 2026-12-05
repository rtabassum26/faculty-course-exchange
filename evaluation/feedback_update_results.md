# Automated verification after the feedback update

Command:

```powershell
.\.venv\Scripts\python.exe manage.py test tests --verbosity 1
```

Observed result in the implementation workspace:

```text
Ran 123 tests in 3.694s

OK
Found 123 test(s).
System check identified no issues (0 silenced).
```

A separate migration consistency check reported `No changes detected`.

The suite uses a real PostgreSQL test database, including separate connections for concurrent actions. It also uses simulated AI responses. The intentional `Gemini request failed: RuntimeError; code=unavailable` warning comes from the provider-failure regression test.

New coverage includes:

- One AI extraction call on submission, with no premature send.
- Automatic course resolution and matching faculty without query-string course selection.
- Server-derived exchange details and a single selected partner.
- Same-course active-request blocking, including simultaneous sends.
- Release after partner decline, coordinator rejection, or cancellation.
- Missing reason and ambiguous-section clarification.
- Dashboard navigation and weekly schedules.
- Private approved/rejected notifications and read actions.
- Historical decision notification backfill without duplicate records.
- At least six distinct scheduled courses per synthetic faculty.
- Unique initial passwords, explicit rotation, and preservation on ordinary seed reruns.
- Authenticated password changes.

Validation environment: Python 3.12, Django 5.2.19, PostgreSQL 16.2. Rerun on the project's Windows/Python 3.13.7/PostgreSQL 17 environment before committing. Template responses were exercised by Django's test client; a pixel-level browser review was not completed in this workspace.

The earlier `results.md` describes the prior 101-test baseline and its three-case live pilot. It remains historical evidence, not a claim that 123 live AI cases have been evaluated.
