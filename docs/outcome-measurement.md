# Outcome Measurement for the Final Sale correction

> Feature notes written during development, before sign-in was added. Today you sign in first
> (see [README](../README.md)): names come from the account, roles limit who may act, and a
> "different operator" or "second name" means a different signed-in account. CP numbers are
> internal build stages.

After a CP6 task is verified, this compares orders on the corrected deals before and
after an effective date with unchanged deals that are still flagged Final Sale by mistake.
It shows a method. No real follow-up data exists, so it shows no real improvement or saving.
Every result carries **Synthetic demonstration — not a real-world outcome.** and
**Operator-attested intervention — not independently verified.**

This document describes the CP8.1 method, `final-sale-outcome-v2`.

## Rehearsal

Use the project environment and a dedicated action directory. The generator writes under
`data/`, which Git ignores.

```sh
export EQT_ACTION_DIR="$(mktemp -d)"
python scripts/make_followup_snapshot.py --scenario improved --out data/snapshots/improved
python -m eqt.data.snapshots register data/snapshots/improved --as-of 2026-07-31 --by "Demo operator"
python -m uvicorn eqt.api.main:app --host 127.0.0.1 --port 8000 --workers 1
```

1. Open [the seeded case](http://127.0.0.1:8000/#/case/QC-CATALOG-01-M-928E726A) in the recorded view.
2. Propose an action plan. Take the **Content** task, "Verify the proposed response", through
   approval, work, evidence, review and verification with a second operator name, as in
   [corrective-actions.md](corrective-actions.md). In the work report enter the effective time 2026-04-01 (UTC).
3. In the plan card choose **Set up measurement**. Pick the new policy, **Refundable**, and
   describe the change. The five confirmed deals are preselected. The three held deals cannot
   be chosen. The effective date comes from the work report. Save.
4. Evaluate the registered snapshot.

Scenarios: `improved`, `unchanged`, `worsened`, `not_implemented`, `immature`
(register with `--as-of 2026-05-31`) and `insufficient`. The generator chooses each outcome.

## What an intervention must state

A specification is locked before evaluation and needs all of these:

- A verified task attempt owned by the team that owns the case's corrective action
  (`Content` for this case). The owner is a proxy for "this task made the correction";
  tasks do not record what was changed, so the declaration below is an attestation.
- An effective time in that task's work report. It is used as the effective date, as a
  **UTC calendar date**. A different date is rejected.
- The change (`final_sale_policy_correction`), the new policy, a description, and the changed
  deals, which must equal the measured deals. Deals must be breaching, covered by the case's
  correction and, where a reply was processed, confirmed.
- The new policy must equal the case's approved `new_policy`. `partial_refund` or
  `bucks_only` orders are therefore not counted as a correction of a case that approved
  `refundable`; the result is `unknown`.

Provenance is read from the task, never chosen. Only local-simulation tasks can be measured,
against synthetic follow-up snapshots. A recorded or real provenance is refused.

## Intervention identity

Two specifications describe the same intervention when they share the case, change, new policy
and effective date and at least one target deal, whichever plan, task, attempt or wording they
use. A version 1 record matches on case, date and deals. The later specification reuses the
identity and is marked **Repeat of an intervention**. A new effective date is a new
intervention; its overlap with earlier ones is still listed. Any specification registered after
a result exists on any of its deals is marked **Registered after results existed**. Nothing is
replaced or hidden. The case revision is stored as provenance and is not part of the identity.

## Method (`final-sale-outcome-v2`)

- **Target.** The declared breaching deals of the recorded merchant case.
- **Comparison.** Deals flagged by mistake in the original data, in the target categories,
  excluding every deal of the case. A comparison deal with an order **inside the follow-up
  window** that is no longer flagged that way leaves both windows. Later orders and the current
  catalog never change who is compared.
- **Windows.** Baseline: original orders before the effective date, ending no later than the
  last order date in the original data. Follow-up: 30 to 365 days from the effective date,
  90 by default. Both are locked in the specification.
- **Baseline data.** Order membership and outcomes are both read from the original snapshot,
  so follow-up rows can never enter the baseline. Orders whose refund or contact status reads
  differently in the follow-up are counted as **baseline drift** and listed, not applied.
- **Configuration.** Only target orders inside the follow-up window decide it. The catalog
  state is reported separately with its date.
- **Measures.** Primary: share of orders refunded. Secondary: share with a customer contact.
- **Intervals.** Newcombe hybrid score interval for each change, combined by the method of
  variance estimates recovery (MOVER) for the difference between the two changes. 95%.
- **Verdict.** See the precedence below.

| Order | Outcome | When |
|---|---|---|
| 1 | refused | the snapshot is invalid; nothing is recorded |
| 2 | `pending` | the data is not mature enough; no configuration or numbers are reported |
| 3 | `not_observed` | a target order in the window is still Final Sale |
| 4 | `unknown` | otherwise, a target order in the window has another unexpected policy |
| 5 | `insufficient` | any of the four cells has fewer than 30 orders, including no orders |
| 6 | `improved`, `worsened`, `inconclusive` | the primary difference's interval excludes zero below, above, or neither |

**The minimum of 30 is provisional and uncalibrated.** It is not a power calculation.

`pending` means the data cannot yet support a result: no completeness declaration, an as-of
date earlier than 21 days after the window, declared coverage that stops too early, or no
order **inside the window** on the measured deals dated its last day. A later order never
counts. Missing data is never treated as zero or as success.

This check only shows the window was observed to its end. It does not detect a gap earlier in
the window, and it covers target and comparison deals together; both rest on the declared
coverage. Sparse data with no order on the last day stays `pending`.

`improved` is relative: it can arise when the comparison deals got worse and the target
held still. It does not show that the correction caused anything, and it states no saving.

## Dates

| Date | Field | Role |
|---|---|---|
| Purchase | `orders.order_date` | Decides cohort and window membership |
| Event | `contact_date`, `escalation_date` | When something happened to an order |
| Redemption | `orders.redemption_date` | Recorded, not measured, sets no cut-off |
| Observation cut-off | snapshot `as_of`, declared `observed_on` | No order, contact or escalation is later |
| Complete through | `covers.*.through` | The author's claim per table; drives maturity |
| Registration | `registered_at` | Audit only |
| Evaluation | `evaluated_at` | Audit only |

The original dataset's cut-off is 2026-04-20, its latest order, contact or escalation date.
**305 of its redemption dates are later, up to 2026-04-30.** The cut-off is not moved, so
earlier baseline records keep their meaning. Redemption enters no rate or verdict. Each new
specification stores the cut-off and that count, and the page shows them. A new follow-up
snapshot may not hold a redemption dated after its own as-of date.

## Completeness declaration and history

`completeness.json` sits beside the CSVs and is part of the snapshot digest. It is the
author's attestation. It is **not proof** that every record arrived.

```json
{"schema": 1, "data": "synthetic", "series": "synthetic-improved", "follows": null,
 "observed_on": "2026-07-31",
 "covers": {"orders": {"from": "2025-04-01", "through": "2026-07-31"},
            "cs_contacts": {"from": "2025-04-01", "through": "2026-07-31"},
            "refunds": {"through": "2026-07-31"}}}
```

Registration rejects a declaration that disagrees with the rows, the as-of date or the
origin, and a future as-of date. A later snapshot of the same data names its predecessor's ID
in `follows`; registration requires the same series, a registered predecessor, no earlier
observation date and intact history.

The page shows one headline only when that lineage says which observation is latest.
Otherwise it shows **Conflicting results** or **Indeterminate**, and every result stays
listed. Neither evaluation order nor a later date decides. A favourable headline is also
withheld when another evaluation of the same intervention is `worsened`, `inconclusive`,
`not_observed` or `unknown`.

## Snapshots and storage

A snapshot holds all six tables. Its ID is a SHA-256 over their content, the synthetic marker
and the completeness declaration. Registration is command line only. It rejects blank or
unrecognised required values, invalid dates, contacts that disagree with their order on
merchant, customer or deal or predate it, escalations that name another order than their
contact or predate it, redemption flags and dates that disagree or predate the purchase,
changed or missing history, rewritten purchase
facts, lost refunds, backdated orders or contacts, duplicate IDs, orphan references, different
columns and rows dated after the as-of date. Only the configured dataset directory can be
registered as original. The digest and history are checked again at evaluation. The API never
returns paths.

Version 2 records are written to `measurement_specs_v2` and `measurements_v2` in the CP6
database. Triggers refuse updates and deletes, and the plan database enforces its declared
foreign keys on new writes. Existing rows are not re-checked.

**Version 1 records are never rewritten or relabelled.** They are shown as **Earlier method**,
with the verdict and limitations they were stored with, and cannot be evaluated again. If the
source case changes, stored results stay readable and are marked **Source changed**; nothing
new can be specified or evaluated. A superseded task attempt is shown the same way. If a case
leaves the recorded run, the results stay available from the API, but its case page does not.

To roll back, revert the CP8.1 commit: version 1 records stay readable by the CP8 code, which
ignores the version 2 tables.

| Route | Purpose |
|---|---|
| GET /api/snapshots | Registered snapshots without paths |
| GET /api/outcomes?plan_id= | Eligibility, verified tasks, specifications, results and history |
| POST /api/outcomes/specs | Lock a specification for a verified task attempt |
| POST /api/outcomes/{spec}/evaluate | Append one result for a follow-up snapshot |

Writes need a unique `request_id`. Exact retries return the saved record. Missing records
return 404, state and integrity conflicts 409, invalid payloads 422.

## Limits

- Completeness, the intervention and operator names are attestations. None is authenticated
  or independently verified.
- Baseline outcomes are frozen at the baseline snapshot. The follow-up had a different time
  to collect refunds, and refund dates are unavailable to correct for it.
- Orders cluster by deal and customer, so the intervals are likely too narrow.
- Concurrent changes are uncontrolled. Nothing here shows cause.
- Synthetic data is not real operational evidence. A snapshot is known to be synthetic by
  its marker file, its declaration and the declared origin. None is tamper-proof.
- A follow-up snapshot, and each snapshot it follows, must stay where it was registered.
- A version 1 record kept no lineage and declared no intervention.
- A version 2 record written before this comparison, precedence and date correction keeps the
  result it was stored with. It is not recalculated.

## Protecting operational state (D6)

No replay, refresh, demo or reset removes or replaces a saved case, decided or not.

| Command | Behaviour |
|---|---|
| `python -m eqt.run` | Writes when no cases exist. Changes nothing if its cases equal the saved ones. Otherwise refused |
| `python -m eqt.run --replace-state` | Despite the name, an **additive refresh**: adds new cases and keeps every saved one unchanged, including cases it no longer produces. Refused if a saved case's evidence differs. Backs up before writing |
| `python -m eqt.demo` | Always uses a new temporary directory, printed at the start. Never touches `data/` or `EQT_STATE_DIR` |
| `python -m eqt.case reset` | Refused while any case, correction, sent message or memory exists. No override |

`--dry-run` and `--fixtures` never save. An unreadable case file is left as it is.

Every write of `cases.json` takes a lock on the state directory, compares with what is on disk
at that moment, and refuses to drop a case, change its evidence, rewrite its history or alter a
recorded decision. The file is replaced atomically. `approve`, `reject` and `reply` hold the
lock from reading to saving.

To rehearse or start over, set `EQT_STATE_DIR` to a new directory. The old one stays intact.

Limits:

- A decision is never carried to different evidence: a conflicting refresh writes nothing at
  all, including its new cases. There is no command to revise a saved case.
- After a merchant message was sent, memory changes the prompts and a `--replay` run stops on a
  cache miss before saving. A refresh then needs different model output, which is not available
  offline.
- `reply` writes the outbox, memory and overlay before the case file. A crash between them can
  leave them ahead of the case.
- The lock is advisory and POSIX-only. It does not guard against editing the files by hand.
  This is not access control.
- The web walkthrough keeps its own directory and reset. Its own decisions are demonstration
  state: **Start over** discards them without a confirmation.

### Walkthrough isolation

The walkthrough directory (`EQT_WEB_STATE_DIR`, default `data/web`) is replaced on reset, so
it may not reach operational state:

- The server refuses to start, and every walkthrough action returns 409, if that directory is,
  contains or lies inside `state/`, `outbox/`, `memory/` or `backups/` of `EQT_STATE_DIR` or
  `data/`, under any path spelling or link.
- It refuses a directory holding cases that no walkthrough created, which covers a command
  line that used another `EQT_STATE_DIR`.
- `run`, `approve`, `reject`, `reply` and `reset` refuse to write into a walkthrough directory.

The checks do not lock out a command that starts writing into an empty walkthrough directory
at the same moment as **Start walkthrough**.
