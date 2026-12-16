# EQT Control Tower

An operations intelligence layer over the MegaDeals sample data (synthetic, about 110K rows).
Deterministic detectors find a breached standard, a model picks which specialists to run, and the
result is a `QualityCase` that a person approves and code re-checks. It is a prototype for a
controlled demonstration, not a production system.

> **Version note.** The business case cites prototype commit `a97d2f8` from the development
> history. This public repository holds the same code, published as a fresh history with the
> confidential case dataset removed; see [dataset/README.md](dataset/README.md) to add it.

## What EQT does and how it is built

It follows marketplace quality problems from detection to independent verification: which
standard is breached, what it may cost, who has to act, what was corrected and what is still open.

```
dataset/*.csv -> DuckDB queries -> detectors and standards -> QualityCase
                                        model (replayed) picks specialists, drafts text
browser (plain ES modules) <-> FastAPI (sign-in, roles) <-> SQLite and JSON files under data/
```

| Folder | Contents |
| --- | --- |
| `eqt/data`, `eqt/sentinel` | Loading, metrics and deterministic detectors |
| `eqt/agents` | Orchestrator, specialists, reply reader and model providers |
| `eqt/quality` | Cases, approvals, action plans, merchant operations and outcome measurement |
| `eqt/api`, `eqt/web` | HTTP API, authentication gate and the browser interface |
| `eqt/integrations` | Zendesk connector |
| `runs/`, `seeds/` | Committed recording, replay cache and the simulated merchant reply |
| `scripts/`, `tests/` | Setup tools and the test suite |
| `docs/` | Feature notes: [action plans](docs/corrective-actions.md), [merchant operations](docs/merchant-operations.md), [outcome measurement](docs/outcome-measurement.md), [Zendesk](docs/zendesk-connector.md) |

## Implemented, simulated and planned

| Status | What |
| --- | --- |
| Implemented | Detectors and standard checks, case queue, Catalog X-ray, approvals and independent verification, local accounts and roles, action plans, read-only Zendesk test-account connector |
| Simulated | The merchant and their reply, email delivery, the follow-up orders used for outcome measurement; model outputs are replayed recordings |
| Planned, not built | CRM and direct email integration, scheduling and alerting, production authentication and hosting |

## Run the Control Tower locally

Use Python 3.11 or later with venv and pip. Start at the repository root. The seed, recorded
run and replay cache are checked in, so the demo needs no .env, API key, Node build, mail account
or database server. The commands below use a POSIX shell.

**First, add the dataset.** The six case CSVs are confidential and are not in this repository.
Copy `merchants.csv`, `deals.csv`, `orders.csv`, `cs_contacts.csv`, `escalations.csv` and
`chatbot_sessions.csv`, unmodified, into [dataset/](dataset/README.md) (or set `EQT_DATASET_DIR`
to their folder). `check_dataset.py` confirms they load.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/check_dataset.py       # the six CSVs are in place and load
python scripts/users.py demo          # creates alex, dana and rita; prints each password once
python scripts/demo_workspace.py      # a new, empty demo workspace on port 8010
```

Open [Control Tower](http://127.0.0.1:8010/) and sign in. Note the passwords when they are
printed: they are stored only as scrypt hashes and there is no reset screen. For the other two
roles run `python scripts/users.py add NAME operator "Display name"` (or `admin`).
The server listens on this computer only. It uses plain HTTP, so do not expose it to a network.
The page can request web fonts and falls back to local fonts when offline.

### Configuration

None is required for the demo. To change settings, copy the template and edit it:
`cp .env.example .env`. The file holds placeholders only and `.env` is ignored by Git. Keys for
model providers are needed only for live model calls, which the demo does not make. Zendesk
settings are described in [docs/zendesk-connector.md](docs/zendesk-connector.md).

### Run the tests

```bash
python -m pytest -q                                      # about 8 minutes
python -m eqt.evaluate > /tmp/eqt-evaluation.json        # offline evaluation
```

### Demonstrate the case

[DEMO.md](DEMO.md) is the step-by-step script. In short: Alex starts the walkthrough, Dana
approves the first email, Alex loads the merchant's simulated reply and submits the correction
task, Dana approves it, Alex records the correction, and Rita verifies it independently. Model
outputs are replayed from the committed recording and no live model runs. Sign-in decides who
did what; the server ignores any name sent by the browser and refuses self-approval and
self-verification. Five deals are confirmed, three remain open and the customer outcome stays
pending until a measurement exists.

**Catalog X-ray** shows all 3,045 flagged deals. Filter for `M-928E726A` to see the eight demo
deals with 96 orders.

### Review merchant health

From **Case queue**, choose **Review merchant health** or open [the review list](http://127.0.0.1:8010/#/health).
The list includes all merchants, including inactive accounts and those with no orders.
Search for [M-13A2D4C5](http://127.0.0.1:8010/#/health/M-13A2D4C5).
Compare 12 prior orders with 15 recent orders. Refunds went from 1 to 4, orders with
contacts from 3 to 7, and escalated orders from 0 to 2. The score moved from 84.6 to
49.0. This triggers review under [the proposed rules](ASSUMPTIONS.md#merchant-health-v1).
Small samples and differences in observation time limit interpretation.

1. Expand **Orders with one or more signals** to inspect the distinct order IDs.
2. Choose **Open local QualityCase**. Only active merchants with sufficient data and a
   score below 55 are eligible. This creates a local investigation without any external action.
3. Return to the list, clear the search and select **Open cases**. Reopening the case shows
   the saved evidence, rules and history. After a new snapshot is loaded by restarting the
   server, **Update case evidence** is available if eligible evidence changed. Prior versions
   are retained. The system never closes a case automatically or treats a score as approval.
4. Related recorded cases link back to the existing case file. The nine-case replay queue,
   walkthrough reset and Catalog X-ray are independent of these local reviews.

GET `/api/health` lists the snapshot, GET `/api/health/{mid}` returns evidence and revisions,
and POST `/api/health/{mid}/case` opens or refreshes an investigation using server-side data.
Use one process and a dedicated local directory (`data/health`, configurable with
`EQT_HEALTH_DIR`). Keep it separate from CLI and web walkthrough directories. This is a
manual snapshot review, with no scheduler, live data feed or automatic merchant contact.

### Read the offline evaluation

Run `python -m eqt.evaluate` with default settings. It validates the committed recording
against fresh detectors and the existing case builder. It reads a cached reply and never
calls a model judge. Each case includes evidence SQL, verdicts, exposure, recommendation,
approver, history and verification. The JSON reports [passing cases, eligible cases] per check.
A completed report can contain failures. Run pytest for regression assertions.

| Check | Calculation and interpretation |
|---|---|
| Evidence and exposure | Compare each recorded breach, metric, value, counts and evidence SQL with recomputation. Compare the full exposure fields separately. This detects drift but shares the production formulas. |
| Hypotheses and uncertainty | For each Final Sale case compare all four query records, observations, rules and verdicts plus presence of an action caveat. Check that the root-cause summary says “not established”. The three cases reuse the same four platform tests. A phrase match cannot establish sound reasoning. |
| Routing | Check the model plan against the demo rubric in `routing_ok`, require completed calls in order, no duplicates and communications last. Platform Final Sale needs exposure and root cause. Merchant Final Sale needs audit and communications. Exposure and root cause are optional there. Merchant drift needs outreach only at merchant scope. Repeat causes need root cause. No specialist fits silent value loss. This is a minimum scope rubric, not a unique optimal plan. |
| Decisions and trace | Rebuild recommendations from recorded findings, compare policy and deal scope to the breach, verify approval requirement, named role, allowed state and approved IDs. Require history, approver attribution where applicable and pending outcome. A matching record cannot authenticate a person. |
| Claim review | For each specialist narrative scan top-level strings for numerals absent from supplied facts using the existing rounding and percentage tolerance, and flag causal or savings phrases for human review. Numbers can match unrelated facts. Wording can trigger false positives or evade detection. Read the original in findings.json before judging. |
| Reply | Compare distinct predicted confirmations to five hand-labelled IDs from the seed. Precision is intersection over predicted IDs and recall is intersection over expected IDs. Check partial intent, the three postponed IDs and guarded confirmations separately. One synthetic reply cannot measure generalization. |
| Memory and follow-up | Report individual booleans for exact changed, held and open ID sets, finance context and tone presence. Check recipient, approval, message scope, totals recomputed for the three held deals, acknowledgement, financial uncertainty, review request and claim flags. These wording checks are specific to this seed. They cannot establish merchant satisfaction. |

The recording includes two inapplicable calls on silent value loss. The platform summary also
uses “causing” where only association is supported. Preserve the recording for audit. Use the
query verdicts and uncertainty caveats when explaining it. No combined score is calculated.

### Troubleshooting

- If port 8010 is occupied, add `--port 8011` to the start command and open that URL. For missing modules,
  activate the virtual environment and use `python -m pip check`.
- For a replay miss or HTTP 503, check the dataset, committed run and cache. Use default
  settings without local overrides, including `EQT_RUN_DIR`, `EQT_DATASET_DIR`,
  `EQT_CONTACT_COST_USD` and `EQT_APPROVAL_THRESHOLD_USD`. Restart after input changes
  because the recorded overview and catalog are cached. Never switch to live execution to fill a miss.
- HTTP 409 can indicate a repeated decision or an unexpected file in the state directory.
  Preserve the old directory and start with a new dedicated empty directory. HTTP 422 means
  the request is invalid. Supply a nonblank single-line name and JSON booleans.
- The separate CLI demo `python -m eqt.demo --replay` scripts the approval and resets CLI state.
  Omitting `--replay` from model-enabled CLI commands can incur live calls. The web demo and
  evaluator require no such commands.

## The flow

```
Sentinel (no model)          4 detectors, each breaching one standard
  -> Orchestrator (model)    picks specialists for each signal
  -> QualityCase             breach, evidence, tested hypotheses, exposure, action, draft
  -> Human approval          required for any catalog correction
  -> LocalOutbox             first email
  -> seeded merchant reply
  -> ReplyReader (model)     what did the merchant commit to?
  -> Correction overlay      only approved deals that the reply names
  -> Standard re-check       deterministic
  -> DealAuditor, then MerchantComms reads memory and sends the second email
```

After the reply is fed in, nothing else needs a person, because the second email only concerns
deals the approval already covers.

## The demo case

Merchant `M-928E726A` has 8 deals wrongly flagged Final Sale. The seeded reply confirms 5 and
holds back 3 pending a finance review. The case ends as `partially_remediated`, the standard
still fails on 3 deals, and the second email asks only about those. It answers the finance concern,
and code writes the orders, refunds and contacts for those 3 deals under the model's text. A
follow-up draft containing any other figure is not sent.

The platform case sits above it: 3,045 of 3,816 Final Sale deals are misconfigured.

| Measure | Value | What it is |
|---|---|---|
| Historical exposure | $267,102 | Extra refunds and contacts on affected orders in the sample |
| Open-order exposure | $44,599 | The same unit cost applied to orders not yet redeemed or refunded |

They are two views of one problem. Do not add them, and do not read either as savings.

## Root cause

Computed by named queries with thresholds fixed in code. No model changes a verdict.

| Hypothesis | Verdict |
|---|---|
| A few merchants produce the bad deals | refuted: the top 10% hold 26% |
| It is specific to some categories | refuted: rates run from 58% to 65% |
| It is a recent regression | refuted: the latest months are no worse than earlier ones |
| A product default sets the flag at creation | inconclusive: no field records how the flag was set |

That misconfigured orders cost more than clean ones is reported separately as an observed
association. It measures impact and says nothing about cause.

## Verification

`config_verified` means the standard passes on the source catalog plus the corrections the
merchant reported. No production catalog is read. Customer outcome is a separate field and stays
`pending`, because no orders exist after the correction. This project has not measured any fall
in refunds or contacts.

## Working with cases

```bash
python -m eqt.case reset
export EQT_ORCHESTRATOR_PROVIDER=gemini EQT_SPECIALIST_PROVIDER=gemini
python -m eqt.run --replay
python -m eqt.case list
python -m eqt.case approve QC-CATALOG-01-M-928E726A --by "Your Name"
python -m eqt.case reply QC-CATALOG-01-M-928E726A --file seeds/replies/M-928E726A.txt --replay
```

`reply --replay` needs the same two provider variables, exported or in `.env`.

`reset` deletes three folders under `data/` (or `EQT_STATE_DIR`): `state/` (cases and the
correction overlay), `outbox/` and `memory/`. It leaves `dataset/`, `runs/`, the model cache and
anything else in `data/` alone. The demo runs it first. Memory is part of the email prompt, so
reset before replaying, or the replay will not find its cached output.

## Connections

- **Zendesk**: a real, read-only connector for a helpdesk **test account**, off until configured.
  One real ticket has been retrieved and correctly left unmatched. Matching a real ticket to a
  deal has only been tested against a local stand-in. See [docs/zendesk-connector.md](docs/zendesk-connector.md).
- **CRM and direct email**: not implemented. They are possible future connectors.

## Data

All data is synthetic: the six case CSVs, placed in [dataset/](dataset/README.md), are used
unmodified, as described in the case's data dictionary. They are not committed here. Money figures are estimates built on the
assumptions in [ASSUMPTIONS.md](ASSUMPTIONS.md). They are not proven savings.

## What is simulated or missing

- The merchant reply is a file, `seeds/replies/M-928E726A.txt`. No inbox is read.
- `LocalOutbox` writes text files. Nothing is delivered, and there is no bounce, threading or
  sender authentication. A real transport would implement the same `send` method.
- The web app has local accounts, server-side sessions and role checks. It is a prototype, not
  production authentication: no password reset, account screen, single sign-on or HTTPS of its own.
  Command-line tools act on local files without signing in; their approver is a flag.
- The correction overlay lives in memory and in `data/state/`. The CSVs are never modified.
- Evidence ID lists may be capped at 1,000. The catalog queries the full dataset.
- The local dashboard has no scheduler or alerting.
- The number check confirms each figure in a model's text appears in its facts. It does not
  check that a sentence uses it correctly. The first email relies on the approver to read it, and
  it states the expected effect of the change ("to reduce contacts and refund requests"), which
  nothing here has measured.
- Root-cause summaries for one merchant quote escalation figures for the whole platform.
- Model prose can lean toward a creation-time cause. The verdict table and the caveat on the
  action are the authoritative statement.

## Level

What runs today: the model chooses the specialists from each signal, and a merchant reply
triggers further agents with no human step in between, shown on a simulated reply. The pipeline
is run by hand and has no scheduling or alerting, so it does not yet meet L8 as a production
pipeline, and the L9 behaviour is a demonstration. It has no write access to production systems.
It is not L10. The Zendesk connector is synchronised by hand and uses no AI.

Decisions and their limits are logged in [ASSUMPTIONS.md](ASSUMPTIONS.md).
