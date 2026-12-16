# Assumptions register

Each entry says what we assumed, why, and what would change if it is wrong.

## Data layer

- **CSVs load into in-memory DuckDB tables at startup.** DuckDB 2.0 pushes casts such as
  `flag::INT` into the CSV reader and then fails to parse `True`. Loading once avoids that and
  costs under a second for 110K rows. Boolean columns are pinned to the types in the data
  dictionary so type sniffing can never change them.
- **A contact costs $4.50** (`EQT_CONTACT_COST_USD`). Every exposure figure that prices contacts
  uses it, so one number moves them all.

## Sentinel exposure definitions

- **policy_misconfig.** Exposure = affected orders x (extra refund per order + extra contacts per
  order x contact cost), comparing misconfigured orders with clean ones. On the full data this
  gives $267,102, matching the $267K frozen fact.
- **merchant_drift.** Exposure per merchant = refunds paid on its orders + its contacts x contact
  cost over the sample. This is the cost the merchant is generating while active, not the
  incremental cost over a healthy merchant. It overstates the avoidable part.
- **merchant_drift, "live deals".** The frozen fact's 504 live deals is the sum of
  `merchants.active_deals`. Only 168 of those deals appear in `deals.csv`. We report both and use
  the 168 deal rows as evidence ids, because those are the only ones we can cite.
- **repeat_root_cause.** Exposure = refunds paid on the escalated orders + escalations x contact
  cost. It leaves out the cost of the original contacts and of lost retention.
- **silent_value_loss.** Exposure = order value of every unredeemed voucher. Some of this is
  normal breakage that the business books as revenue, so it is a measure of value the customer
  did not receive, not money the company loses. Evidence ids are the top 50 merchants by
  unredeemed value; the full set is reproducible from the signal's SQL.
- **Evidence id cap.** Signals carry at most 1,000 ids per list inline, set `truncated` when
  capped, and always carry the SQL that regenerates the full set.

## Agents

- **The orchestrator's choice is constrained, not scripted.** Opus picks specialists from a closed
  set enforced by the output schema. A default plan per signal type exists only for dry runs and
  for when the model call fails, and every finding records which of the three decided
  (`orchestrator`, `dry_run_default`, `fallback_default`).
- **BlastRadius makes no model call.** Counting open orders and multiplying by a unit cost is a
  sum. It shows in the ledger at $0, which is the point.
- **"Open order" = not redeemed and no refund requested** on a misconfigured deal. Those are the
  orders where fixing the policy now can still prevent a refund request.
- **Models write prose, code writes numbers.** LLM schemas have no numeric fields. The email
  draft is checked after generation: any number in the body that is not in the facts the model
  was given is listed in the result's `note`.
- **Opus calls opt in to server-side refusal fallback** (`fallbacks="default"`), so a declined
  orchestrator call is retried on another model inside the same request before our own default
  plan kicks in.
- **Run selection.** A run handles every platform signal plus the top 2 scoped signals per type
  by exposure (`--per-type`). Enough for the demo, bounded in cost.
- **LLM cache lives in `runs/cache/`, which is committed,** so `python -m eqt.run --replay` works
  from a clean clone with no API key. The committed outputs are Gemini's, so a clone without
  `.env` must set both `EQT_*_PROVIDER=gemini`; `eqt.demo --replay` does that itself.

## Model providers

- **Provider is configuration, not code.** `EQT_ORCHESTRATOR_PROVIDER` and
  `EQT_SPECIALIST_PROVIDER` pick anthropic (default), gemini, deepseek or openai for each role
  independently. Gemini, DeepSeek and OpenAI share one OpenAI-compatible adapter.
- **No cross-provider fallback.** If a provider fails after its retries, the call is logged in
  the ledger (`source: error`) and in `run.json`, the run exits non-zero, and no other provider
  is tried. Anthropic's own refusal fallback stays inside Claude and the served model is
  recorded, so it is visible.
- **Structured output differs by provider.** Anthropic, Gemini and OpenAI enforce the JSON
  schema server-side. DeepSeek only guarantees valid JSON, so the schema goes in the prompt,
  Pydantic validates, and empty or invalid answers are retried (`EQT_MAX_ATTEMPTS`, default 3).
  Tokens spent on failed attempts are still charged in the ledger.
- **Output tokens are billed as total minus prompt** for OpenAI-compatible providers, so
  thinking tokens count even when a provider leaves them out of `completion_tokens`.
- **Prices are list prices from each pricing page on 2026-12-14.** DeepSeek at peak rates
  (off-peak is half). `EQT_FREE_TIER=gemini` sets the paid amount to $0 and keeps the list
  price beside it, so the ledger shows both.
- **Changing provider or model changes the cache key**, so `--replay` replays exactly the
  provider and model that produced the committed outputs.

## QualityCase

- **One standard per detector.** Limits are zero for misconfigured deals, active critical
  merchants and preventable repeat escalations. The 30% ceiling on unredeemed vouchers is our own
  choice; the brief sets none.
- **Priority ranks the kind of money first:** measured avoidable cost, then observed cost, then
  customer value. Within a kind, open-order exposure, else historical. Unredeemed value is partly
  normal breakage, so raw dollars would put it first for the wrong reason. Cases overlap and are
  never summed.
- **Two exposure figures** for Final Sale: historical, and open-order (same unit cost on orders
  neither redeemed nor refunded). Open is not limited by voucher age, so some of those orders may
  no longer be actionable. Neither figure is a savings estimate.
- **Hypothesis thresholds:** merchant concentration needs the top 10% to hold 50% or more;
  category needs a 15 point spread; regression needs the latest 3 months with 100+ deals to run
  10 points higher. The product-default hypothesis is inconclusive because `deals.csv` has no
  provenance field.
- **Approval** is required for every catalog correction, and for any action whose exposure is
  above `EQT_APPROVAL_THRESHOLD_USD` (default $1,000). The approver role `ops_lead` is a flag in the command-line
  tools; the web app instead checks the signed-in account (local prototype authentication).
- **A reply applies only approved deals that it names.** ReplyReader extracts; code intersects
  its list with the approval and with the ids written in the reply. A merchant who says "all of
  them" without ids confirms nothing, which errs toward leaving the case open.
- **The second email is sent without a new approval** when it only concerns deals already
  approved.
- **The overlay corrects `deals` only.** Past orders keep their flag, so historical exposure does
  not change after a correction.
- **`config_verified` rests on the merchant's word.** No production catalog is read. Customer
  outcome stays `pending`.
- **The follow-up email gets no amounts, contacts or rates.** Code writes the figures for the
  still-open deals: orders, refunds recorded and contacts linked by order id, to date in the
  sample. Nobody reviews this email, so a draft with a figure outside its facts is held. That
  check reads digits only and would miss a number spelled out.
- **RootCause is told that refuted hypotheses support no other one.** This is an instruction to
  a model, so the verdict table and the caveat on the action stay authoritative.
- **`EQT_BUDGET_USD` is checked before each live call, per process, at list price.** It does not
  remember spend from earlier runs.

## Merchant health v1

The score is an internal triage rule. It has no fitted probabilities, causal interpretation or
validated predictive performance. The source quality trajectory is a different field and still
drives the existing merchant drift detector.

**Observation.** Use two adjacent three-calendar-month purchase cohorts ending in the latest
observed order month. For this snapshot they are October–December 2025 and January–March 2026.
The last month can be partial. Outcomes use all available linked records, irrespective of event
date. Refund dates are unavailable. A recent order can have less follow-up. This comparison
cannot reconstruct what was known at an earlier date. There are no historical response time
or catalog snapshots, so their current values are shown as context only.

**Calculation.** Count distinct orders with each signal divided by all orders for the merchant
in that cohort. Repeated contacts and escalations count once per order per signal. Signals can
overlap. For each rate subtract weight × min(rate / cap, 1) from 100. Round the final score
to one decimal before classification. Intermediate deductions shown to two decimals may not
sum exactly to the displayed result.

| Signal | Weight | Rate cap | Rationale |
|---|---:|---:|---|
| Refunded order | 40 | 50% | Direct recorded financial outcome. Half of orders refunded exhausts this deduction. |
| Order with a contact | 35 | 100% | Broad friction proxy. Some contacts are benign, so the penalty rises gradually. |
| Order with escalation | 25 | 25% | Sparse and overlaps with contacts. Saturate sooner but cap the total influence. |

**Review thresholds.** Healthy is 70–100, Watchlist 55–69.9, At Risk 40–54.9 and Critical
below 40. These proposed bands distinguish losses above 30, 45 and 60 points. The active
merchant trigger requires more than 45 points lost, so no single indicator can open a case.
At least ten orders per period limits one order to ten percentage points of a rate. Below that
minimum, retain counts and withhold the score. Compare only two scored periods. Flag a score
decline of 15 or more with a contributing rate rising by at least 10 percentage points, or the
reverse for improvement. The thresholds correspond to one middle band and one order at the
sample floor. Neither is a significance test. Several signals on the same order can still move
the score materially. Calibrate these choices against reviewed cases and later outcomes before
using them for consequential decisions.

**Case evidence.** STD-HEALTH-01 is a local review rule outside the recorded four-standard run.
The breach stores points lost against a 45-point limit. Evidence stores the health score, policy,
cohorts, component counts, affected order IDs, SQL and parameters. Severity follows the health
band. The historical dollar field contains recorded recent-cohort refunds alone. It must not be
added to platform exposure or interpreted as intervention savings. No open exposure, reduction
in contacts or other post-intervention result is inferred.
