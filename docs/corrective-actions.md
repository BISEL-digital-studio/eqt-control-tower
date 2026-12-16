# Corrective Action Management

> Feature notes written during development, before sign-in was added. Today you sign in first
> (see [README](../README.md)): names come from the account, roles limit who may act, and a
> "different operator" or "second name" means a different signed-in account. CP numbers are
> internal build stages.

This file documents the implemented behaviour.

## Local rehearsal

Use the existing environment with the README requirements. From the project root run
`python -m uvicorn eqt.api.main:app --host 127.0.0.1 --port 8000 --workers 1`.
Use a fresh dedicated EQT_ACTION_DIR to rehearse without touching existing plans.
Run `python -m pytest -q` and `python -m eqt.evaluate` for offline regression.

1. Open [Merchant Health](http://127.0.0.1:8000/#/health/M-13A2D4C5).
   Open a local QualityCase if needed, then select **View action plans**.
   Alternatively open [the seeded case](http://127.0.0.1:8000/#/case/QC-CATALOG-01-M-928E726A)
   and select **Action plans**. Its local work is separate from walkthrough approvals.
2. Select **Propose action plan**. The first suggestion uses the saved standard, scope,
   contributing signals and unresolved IDs when available. Edit objective, rationale,
   tasks, owners, priority, local deadlines and acceptance checks. Use demo names only.
   Save the draft. A subsequent plan starts with a blank task to avoid duplication.
3. Edit the draft or add work. Request approval on a task. A named local operator must
   approve or reject it with a reason. No existing decision carries over to a new task.
4. Start approved work. Block it to record a dependency, flag a local escalation and
   resume when appropriate. Overdue flags use the server clock on read. Refresh plans
   to recompute them. Flags do not dispatch alerts or communicate with a merchant.
5. Report work with notes and an optional simulated effective time. Submit a separate
   execution record or reference as text. Never enter private data or credentials.
   No file paths are opened and no links are fetched.
6. Have a different operator read the criterion, baseline and evidence. Record review
   findings, then verify completion with independent evidence or fail the check. Reports,
   submissions and reviews do not count as completion. Verification is manual.
7. Inspect progress, source evidence and the revision history. Reopen failed or verified
   work with a reason and a new deadline. Previous attempts remain in the audit history.
   Full verification requires all tasks to be verified. Cancellation never counts as success.

## Contracts and boundaries

- GET `/api/plans?source=health&case_id=QC-HEALTH-01-M-13A2D4C5` returns the source
  revision, editable proposal, owner and priority options, and plans with progress,
  overdue IDs, allowed commands and events. Sources are health, recorded and walkthrough.
- POST `/api/plans` takes source, case_id, revision, actor, request_id, plan (objective,
  rationale) and tasks. A task has title, description, owner, priority, due_at with time
  zone and criterion. Send a unique request ID per operation. The response is the plan.
- GET `/api/plans/{id}` returns the plan, baseline QualityCase, progress, events,
  commands and intervention metadata. Add `?version=1` for an immutable historical view.
- POST `/api/plans/{id}/commands` takes version, request_id, actor, reason, action and
  task_id for task operations. Supply plan for edit_plan or task for add, edit and reopen.
  Only report accepts effective_at. See eqt/quality/actions.py for the transition table.
  Missing IDs return 404, stale or invalid transitions 409, invalid payloads 422.
  Exact retries against the current source return the saved response. Reload before
  retrying changed commands.

The server builds the evidence reference from source instance and a SHA-256 digest of
the typed QualityCase. Each task inherits its plan's pinned finding. Source changes
freeze old versions. A new walkthrough has its own UUID, even with identical content.
Pre-checkpoint walkthroughs without an instance marker can still be viewed, but cannot
create plans. Preserve them and use a separate new workspace for planning.

Priorities P1 through P4 default to 24, 72, 168 and 336 elapsed hours from proposal time.
These are editable simulation defaults. Merchant ownership is limited to merchant scopes.
Every task uses the Human Gate on an isolated copy with mandatory approval. Changes to
approved work require reopening and a new decision. An approval authorises only a local
simulation. Independent review checks names against the executor, reporter and submitter.
Names and the ops_lead role flag are not authenticated identities. Use only on localhost.

The standard-library SQLite store at `data/actions/plans.sqlite3` (or EQT_ACTION_DIR)
combines command deduplication, expected-version checks, state and audit history in a
transaction. Each accepted command appends a full plan snapshot and event. Version one
pins the original case. SQLite avoids coordinating several independent JSON writes
and requires no daemon or extra package. Do not put this directory under a resettable
workspace. Local records are not tamper-proof. Large histories may require pagination.
No automatic source-case closure or production writes occur.

The baseline includes the case's available metrics and evidence. A reported attempt is
identifiable by plan, task and attempt. Its report time, optional effective time, simulation
mode and verification remain separate. Earlier attempts are available through version reads.
Outcomes, cost and savings remain unknown. No causal inference, scheduled monitoring,
external approval, attachment upload or financial decision is implemented.
