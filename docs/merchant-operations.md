# Merchant Operations

> Feature notes written during development, before sign-in was added. Today you sign in first
> (see [README](../README.md)): names come from the account, roles limit who may act, and a
> "different operator" or "second name" means a different signed-in account. CP numbers are
> internal build stages.

Use **Merchant Operations** in the sidebar for the local queue. Start a conversation
from **Action plans** in a merchant case or an open Merchant Health investigation.
The first saved operation creates the conversation. Platform cases have no recipient.

## Isolated rehearsal

Use the existing project environment and prepared synthetic dataset. From the repository root run

```sh
demo_root=$(mktemp -d)
export EQT_ACTION_DIR="$demo_root/actions"
export EQT_HEALTH_DIR="$demo_root/health"
export EQT_WEB_STATE_DIR="$demo_root/web"
python -m uvicorn eqt.api.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Open [the At Risk merchant](http://127.0.0.1:8000/#/health/M-13A2D4C5).
Use only synthetic statements and demo operator names. All saved content is local
plaintext. No email, file upload, model provider, webhook or attachment reader is used.
The legacy seeded walkthrough still uses its own replay and simulated outbox.

### A dated commitment

1. Open the local QualityCase, view action plans and save the proposed plan.
2. Open Merchant Operations. Prepare an initial draft with that plan selected.
   Review the exact body. Request approval, approve with a name and reason, then
   simulate dispatch. Check the receipt in **Simulated outbox**. Editing approved text
   returns it to draft. Each replacement needs its own approval.
3. Register a reply using the sent message's button. Use the synthetic statement
   “We will send the affected order records by 2026-12-16.” Run ReplyReader.
   Compare the quote and date to the original and record a reply review.
4. Confirm the promise and link it to the investigation task. Review any date
   differences. A task deadline is an internal date and never fills in a promise.
5. Submit fulfilment evidence using a synthetic record reference. This leaves the
   linked task unchanged. Return to the case, request task approval, approve, start,
   report work and submit separate evidence. Have another operator review and verify
   the task. Return to the conversation and independently verify fulfilment, recording
   how the records were reconciled. Check the audit history and prior versions.
6. Reopen for further investigation when needed. A reopened CP6 task requires
   relinking the new attempt for subsequent commitment verification.

### An ambiguous reply

Register “We will look into it.” Run ReplyReader. The uncertain wording stays in
the review queue until an operator records a reply review. No promise or due date
is created. Schedule a follow-up on the message with an internal owner, date and
reason to clarify scope. Complete it with a note. A clarification draft must go
through the same approval steps as the initial message.

For reproducible dates run the two fixture tests, which freeze UTC at 2026-12-14.

```sh
python -m pytest -q tests/test_operations.py -k 'full_health_journey or ambiguous_and_internal_reminder'
python -m pytest -q
python -m eqt.evaluate
```

## Operating rules

- The inbox groups records by case revision. Filter by merchant name or ID, case ID,
  queue and status. Select a metric to narrow the results. Counts exclude historical
  sources. Merchant timeline shows matching messages in reverse creation order.
- MerchantComms uses local templates for initial, clarification, follow-up, reminder,
  missed and evidence requests. It uses saved review facts and optional plan context.
  Review every draft for relevance, scope and sensitive content.
- ReplyReader uses an offline English rule set for operator-entered messages without
  replay fixtures. It recognises a limited set of first-person future actions and
  explicit ISO dates with “by” or “on”. Relative dates, unsupported phrasing, multiple
  dates and conditional language need manual review. Request clarification for
  missing or incorrect interpretations. The reader can miss or misclassify wording.
  No model confidence or inferred completion date is assigned. Original bodies are
  retained verbatim. Record changed terms by withdrawing the old promise with a reason
  and confirming a new statement from a separate reply.
- Confirmed promises without evidence are flagged. The upcoming window includes
  today through three days ahead. A date is missed only after the UTC day ends.
  Repeated misses count distinct currently missed or previously escalated missed
  promises in the same conversation. Task date and attempt conflicts are flagged.
  Evidence is a manual text reference. Only the operator can judge its substance.
  An independent verifier must differ from the evidence reporter and any linked
  task's execution, reporting and submission names. A verified task on the same
  attempt is required when linked. Verification never closes the source case.
- Refresh to recalculate deadlines. Internal reminders cannot be backdated.
  Flags prompt a human escalation request. Its saved triggers, previous state and
  references remain available after lead review. No scheduler sends notifications.
  A missed date alone says nothing about the underlying quality issue.
- Operator names and the server's ops_lead role simulate identity. This is a
  single-user localhost rehearsal with no production authentication or tamper protection.

## Distinguishing promises

The conversation fixes the merchant, source and case revision. Confirmation,
reopening and missed-date checks compare the quote and promised date. Text
comparison ignores case and collapses whitespace. Missing and explicit dates
are distinct. Different wording or deadlines distinguish separate promises.

Record the scope in the original outbound request before approval. For example,
use these two lines together.

```text
Requested document: Refund register
Requested deliverable: Summary
```

The document identifies the source material. The deliverable identifies the
output, such as a summary or an itemised export. Each label is read independently
from the simulated sent message linked to the reply. Identical repeated values
are accepted. Blank, missing or conflicting values leave that attribute unknown.
A conflict in one attribute does not erase the other.

For an unlabelled single-document request, the exact message “Please send only
the <name>” can identify the document when the subject and the plan objective
saved at draft creation both equal <name>. Older drafts without a saved objective
cannot use this fallback. Prefer explicit labels. No other free text is parsed for
scope. Synonyms and paraphrases require human judgment.

With matching wording and dates, two different known documents or two different
known deliverables establish distinct obligations. Otherwise a matching active
promise blocks confirmation and reopening. A less detailed or more detailed
restatement alone never establishes a difference. Seek clarification if blocked.
A rejected candidate remains available for review. The previous status, version
and event history remain intact.

Plan IDs preserve workflow provenance. Task links must respect the original
plan when present. Changing a task link or editing a plan later cannot redefine
the saved request. Message and commitment IDs locate evidence only. Repeated
misses require a distinguishable pair among current overdue promises and
previously escalated missed promises. Previously saved triggers and historical
snapshots stay unchanged.

## Storage and API

CP7 adds one table, conversations, lazily on the first write in the CP6 database
at data/actions/plans.sqlite3 or under EQT_ACTION_DIR. Each accepted operation
appends a JSON snapshot containing the event history and any LocalOutbox receipt.
The columns are id, version, revision, request_id, signature and snapshot.
The primary key is (id, version). Request IDs and (revision, version) are unique.
Each conversation ID derives from source, case ID and CP6 evidence revision.
The same SQLite transaction checks CP6 plan membership and task attempts. Original
CP6 tables, CSVs and recorded runs remain unchanged. Historical sources are read-only.
Full snapshots and client-side filtering are intended for small local histories.

| Route | Request and result |
|---|---|
| GET /api/operations | Array of conversations with current, flags by record ID, plans and operator role. Pass both source and case_id to load one current conversation, including an empty version zero. |
| GET /api/operations/{id}?version=1 | Saved snapshot at a positive integer version, without computed flags. |
| POST /api/operations | Apply one operation. Returns the saved snapshot with id, merchant, name, band, finding, source, case_id, revision, version, messages, commitments, reminders, escalations, outbox and events. |

POST JSON requires source (health, recorded or walkthrough), case_id, revision
from GET, integer version, unique request_id, actor, reason and action. Short
fields allow 120 characters, reasons 1,500 and message bodies 12,000. Use target
for the relevant record ID. The server supplies timestamps, role and status.

| Action | Additional fields |
|---|---|
| draft | kind and optional plan_id |
| edit | target, subject, body |
| submit, approve, reject, dispatch | outbound target |
| receive | subject, body and optional sent message target |
| process, acknowledge | inbound target |
| confirm, dismiss, dispute, withdraw, reopen | commitment target |
| link | commitment target, plan_id, task_id |
| deliver, verify | commitment target and separate evidence in reason |
| schedule | message or commitment target, owner, reminder as YYYY-MM-DD |
| complete | reminder target and completion notes in reason |
| escalate | flagged commitment or overdue reminder target |
| review | escalation target and lead decision in reason |

Exact retries against a current source return the saved response. Reload after
a conflict. Changed requests require a new key. Unknown snapshots return 404,
state or authority conflicts 409 and schema violations 422. SQLite failures return
503. The standard FastAPI OpenAPI schema includes the Operation request model.
