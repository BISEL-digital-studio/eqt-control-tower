// Outcome measurement inside a plan card. The server computes every number and verdict.
import { api } from "./api.js";
import { el, mark, percent, count } from "./ui.js";
import { actor, role, signature, who } from "./identity.js";

const muted = s => el("p", { class: "small" }, s);
const more = (title, ...nodes) => el("details", {}, el("summary", {}, title), ...nodes);
const group = (...nodes) => el("div", { class: "actions" }, ...nodes);

const VERDICTS = {
  improved: ["good", "Improved vs. comparison", "Improved relative to the comparison deals, observed after correction."],
  worsened: ["failed", "Worsened vs. comparison", "Worsened relative to the comparison deals, observed after correction."],
  inconclusive: ["idle", "Inconclusive", "The 95% interval for the difference includes zero."],
  insufficient: ["medium", "Insufficient sample", "At least one cell has too few mature orders."],
  pending: ["waiting", "Pending", "No mature follow-up result yet. Nothing is reported as zero."],
  unknown: ["medium", "Unknown", "Follow-up orders show a policy that is neither the declared correction nor Final Sale."],
  not_observed: ["high", "Correction not observed", "Follow-up orders in the window still show Final Sale on target deals."],
};
const NO_HEADLINE = {
  conflicting: ["high", "Conflicting results", "Evaluations disagree, so none is put forward. Read each one below."],
  indeterminate: ["medium", "Indeterminate", "These snapshots have no established order, so none counts as the latest."],
};
const POLICIES = { refundable: "Refundable", partial_refund: "Partial refund", bucks_only: "Bucks only" };
const label = verdict => VERDICTS[verdict][1];
const day = stamp => stamp ? stamp.slice(0, 10) : "not declared";

function points(x) {
  const value = Number((x * 100).toFixed(1)) || 0; // never "-0.0"
  return (value > 0 ? "+" : "") + value.toFixed(1) + " pts";
}
const interval = c => c ? `${points(c.difference)} (${points(c.low)} to ${points(c.high)})` : "Not reported";
const cellText = (cell, key) => cell.orders
  ? `${percent(cell[key].rate)} · ${count(cell[key].count)} of ${count(cell.orders)}` : "No orders";

function button(text, fn, primary = false) {
  const b = el("button", { type: "button", class: primary ? "btn primary" : "btn" }, text);
  b.onclick = fn;
  return b;
}

function field(text, control) {
  return el("label", { class: "label" }, text, control);
}

function input(type, value = "") {
  const node = el("input", { type, maxlength: "120" });
  node.required = true;
  node.value = value;
  return node;
}

function select(options) {
  const node = el("select", {}, options.map(([v, text]) => new Option(text, v)));
  node.required = true;
  return node;
}

function checkbox(deal) {
  const box = el("input", { type: "checkbox", value: deal.id, style: "display:inline;width:auto;min-height:0;margin-right:8px" });
  box.checked = deal.selectable;
  box.disabled = !deal.selectable;
  return { box, node: el("label", { class: "small", style: "display:block" }, box,
    deal.id + (deal.selectable ? "" : " · not confirmed as changed")) };
}

// One key per form content, so a repeated click or retry is applied once.
function form(title, nodes, endpoint, payload, done) {
  // Measurement is the analyst's work. Others read the result.
  if (role() !== "analyst") return muted(`${who("analyst")} does this step.`);
  const error = el("p", { class: "problem", role: "alert" });
  const save = el("button", { type: "submit", class: "btn primary" }, title);
  const f = el("form", { class: "column" }, el("h4", {}, title), ...nodes,
    signature(), error, group(save));
  let key = crypto.randomUUID();
  f.oninput = () => { key = crypto.randomUUID(); };
  f.onsubmit = async event => {
    event.preventDefault();
    if (save.disabled) return;
    save.disabled = true;
    error.textContent = "";
    try {
      await api("POST", endpoint, { ...payload(), actor: actor(), request_id: key });
      await done(title + " · saved");
    } catch (e) {
      error.textContent = e.message;
      save.disabled = false;
    }
  };
  return f;
}

function table(result) {
  const headers = ["Group and measure", "Before", "After", "Change (95% interval)"];
  const row = cells => el("tr", {}, cells.map((c, i) => el("td", { "data-label": headers[i] }, c)));
  const rows = result.metrics.flatMap(m => [
    ...[["Target", "target", m.target_change], ["Comparison", "comparison", m.comparison_change]].map(
      ([name, id, change]) => row([name + " · " + m.label, cellText(result.cells[id].before, m.key),
        cellText(result.cells[id].after, m.key), interval(change)])),
    row([el("strong", {}, "Difference between changes · " + m.role), "—", "—",
      el("strong", {}, interval(m.difference))]),
  ]);
  return el("table", {}, el("thead", {}, el("tr", {}, headers.map(h => el("th", { scope: "col" }, h)))),
    el("tbody", {}, rows));
}

// Version 1 results predate the declaration, the window bound and the catalog date.
function configurationText(c) {
  if (!c) return "Configuration · not yet checked against follow-up data.";
  const missing = c.deals_without_followup_orders.length;
  const gap = missing ? ` ${missing} target deals have no orders in the window.` : "";
  if (c.status === "no_orders") return "Configuration · no orders on the target deals in the window. Nothing observed.";
  if (c.status === "corrected")
    return `Configuration · ${count(c.followup_orders)} orders in the window show the correction.${gap}`;
  if (c.status === "unknown")
    return `Configuration · ${count(c.other_policy_order_ids.length)} orders show another policy, ` +
      `not ${POLICIES[c.expected_policy]}. Correction unknown.${gap}`;
  return `Configuration · ${count(c.final_sale_order_ids.length)} orders still show Final Sale.${gap}`;
}

function catalogText(c) {
  if (!c?.catalog) return "";
  const { observed_on, final_sale_deal_ids: still, other_policy_deal_ids: other } = c.catalog;
  const state = still.length || other.length
    ? `${count(still.length)} target deals on Final Sale and ${count(other.length)} on another policy`
    : "target deals show the declared policy";
  return `Catalog, reported separately · as of ${observed_on}: ${state}.`;
}

function driftText(drift) {
  if (!drift) return "";
  const total = key => drift.target[key].length + drift.comparison[key].length;
  return `Baseline drift · ${count(total("refunded_changed"))} baseline orders changed refund status and ` +
    `${count(total("contacted_changed"))} changed contact status in the follow-up. Not applied to the result.`;
}

function completenessText(m) {
  const c = m.completeness;
  if (!c) return m.protocol_version ? "Completeness · no declaration in this snapshot."
    : "Completeness · not recorded by the earlier method.";
  return `Completeness declared by the snapshot author · observed ${c.observed_on}, orders through ` +
    `${c.covers.orders.through}, contacts through ${c.covers.cs_contacts.through}, refunds through ` +
    `${c.covers.refunds.through}. An attestation, not proof that every record arrived.`;
}

function measurementBlock(m) {
  const r = m.result;
  const sizes = r.cells && ["target", "comparison"].map(g =>
    `${g} ${count(r.cells[g].before.orders)} before, ${count(r.cells[g].after.orders)} after`).join(" · ");
  return el("div", { class: "column measurement" },
    muted(`Data observed ${day(m.observed_on)} · evaluated ${day(m.evaluated_at)} by ${m.evaluated_by} · ${label(r.verdict)}`),
    muted(completenessText(m)),
    (r.pending_reasons || []).length ? el("ul", { class: "small" }, r.pending_reasons.map(x => el("li", {}, x))) : "",
    muted(configurationText(r.configuration)),
    catalogText(r.configuration) ? muted(catalogText(r.configuration)) : "",
    r.metrics ? table(r) : "",
    sizes ? muted("Mature orders · " + sizes) : "",
    driftText(r.drift) ? muted(driftText(r.drift)) : "",
    r.dropped_comparison_deal_ids.length ? muted(
      `${count(r.dropped_comparison_deal_ids.length)} comparison deals changed during follow-up and were dropped.`) : "",
    m.registered_before_specification ? muted("This snapshot was registered before the specification was locked.") : "");
}

function history(measurements) {
  const headers = ["Data observed", "Evaluated", "Verdict", "Snapshot"];
  const row = m => el("tr", {}, [day(m.observed_on), day(m.evaluated_at), label(m.result.verdict),
    m.snapshot_id.slice(0, 10)].map((c, i) => el("td", { "data-label": headers[i] }, c)));
  return el("table", {}, el("thead", {}, el("tr", {}, headers.map(h => el("th", { scope: "col" }, h)))),
    el("tbody", {}, measurements.map(row)));
}

function relatedList(related) {
  const text = r => `${r.relation === "same_intervention" ? "Same intervention" : "Same deals, different intervention"} · ` +
    `plan ${r.plan_id.slice(0, 8)} · effective ${r.effective_date} · ${r.followup_days} days · ` +
    `${count(r.shared_deal_ids.length)} shared deals · ` + (r.verdicts.length
      ? r.verdicts.map(v => `${label(v.verdict)} (data ${day(v.observed_on || v.as_of)})`).join(", ")
      : "not evaluated");
  return [el("p", { class: "small" }, el("strong", {}, "Other evaluations of these deals")),
    el("ul", { class: "small" }, related.map(r => el("li", {}, text(r))))];
}

function declarationNote(spec) {
  const d = spec.declaration;
  if (!d) return muted("Earlier method · no intervention declaration was recorded.");
  return el("div", { class: "column" },
    el("p", { class: "note" }, el("strong", {}, d.label)),
    muted(`Declared change · Final Sale to ${POLICIES[d.new_policy]} on ${count(d.changed_deal_ids.length)} deals, ` +
      `effective ${spec.effective_date} (UTC) · declared by ${d.declared_by}. Provenance ${spec.effective_provenance}, ` +
      `from the task's local simulation mode.`),
    muted("Operator description · " + d.description));
}

function evaluateForm(spec, snapshots, evaluated, done) {
  const usable = snapshots.filter(s => s.id !== spec.baseline_snapshot_id && !evaluated.has(s.id)
    && s.origin === "synthetic");
  if (!usable.length) return muted(evaluated.size ? "No other follow-up snapshot is registered."
    : "No follow-up snapshot is registered. Registration is done on the command line.");
  const choice = select(usable.map(s => [s.id, `${s.origin} · as of ${s.as_of} · ${s.id.slice(0, 10)}`]));
  return form("Evaluate snapshot", [field("Follow-up snapshot", choice)],
    `/api/outcomes/${spec.id}/evaluate`, () => ({ snapshot_id: choice.value }), done);
}

// Walkthrough only. The server writes and registers the invented data; no path is sent.
function followupForm(spec, done) {
  const scenario = select([["improved", "Improved: fewer refunds and contacts"], ["unchanged", "Unchanged"],
    ["worsened", "Worsened: more refunds and contacts"]]);
  return el("div", { class: "column" },
    el("p", { class: "note" }, "You choose what the invented later orders look like. It demonstrates the method, not a real result."),
    form("Run synthetic follow-up", [field("Scenario", scenario)],
      `/api/outcomes/${spec.id}/followup`, () => ({ scenario: scenario.value }), done));
}

function specCard(item, number, labels, snapshots, done, source) {
  const { spec, measurements, headline, status, legacy, synthetic, related } = item;
  const [tone, title, sentence] = headline.verdict ? VERDICTS[headline.verdict]
    : NO_HEADLINE[headline.state] || VERDICTS.pending;
  const shown = measurements.find(m => m.id === headline.measurement_id);
  const limitations = (shown || measurements.at(-1))?.result.limitations || item.pending.limitations;
  const evaluate = () => evaluateForm(spec, snapshots, new Set(measurements.map(m => m.snapshot_id)), done);
  const open = () => source === "walkthrough" ? followupForm(spec, done) : evaluate();
  const w = spec.windows;
  return el("div", { class: "plan-task" },
    el("div", { class: "marks" }, mark(tone, title),
      synthetic ? mark("high", "Synthetic") : "",
      legacy ? mark("idle", "Earlier method") : "",
      status === "source_changed" ? mark("medium", "Source changed") : "",
      status === "superseded_attempt" ? mark("idle", "Superseded attempt") : "",
      spec.repeats_intervention ? mark("medium", "Repeat of an intervention") : "",
      spec.after_results ? mark("medium", "Registered after results existed") : ""),
    el("strong", {}, `Specification ${number} · ${count(spec.target_deal_ids.length)} target deals`),
    synthetic ? el("p", { class: "note" }, el("strong", {}, labels.synthetic), " Invented follow-up data.") : "",
    declarationNote(spec),
    el("p", {}, sentence),
    muted(`Effective ${spec.effective_date} (${spec.effective_provenance}) · follow-up ${w.followup_start} to ` +
      `${w.followup_end} · minimum ${spec.minimum_sample} mature orders per cell · protocol ${spec.protocol_version}`),
    spec.temporal ? muted(`Cohorts use order dates. Baseline cut-off ${spec.temporal.baseline_cutoff}, ` +
      `the latest order, contact or escalation date. ${count(spec.temporal.redemption_dates_after_cutoff)} ` +
      "redemption dates fall after it; redemption is not measured.") : "",
    item.pending ? muted(`No evaluation yet · results from ${item.pending.ready_on}.`) : "",
    shown ? measurementBlock(shown) : "",
    measurements.length > 1 ? history(measurements) : "",
    measurements.filter(m => m !== shown).map(m =>
      more(`Comparison · data ${day(m.observed_on)} · ${label(m.result.verdict)}`, measurementBlock(m))),
    related.length ? relatedList(related) : "",
    el("p", { class: "small" }, el("strong", {}, "Limitations")),
    el("ul", { class: "small" }, limitations.map(x => el("li", {}, x))),
    more("Traceability · snapshots, deals and order IDs",
      muted("Baseline snapshot " + spec.baseline_snapshot_id),
      measurements.map(m => muted(`Follow-up snapshot ${m.snapshot_id} · ${m.origin} · as of ${m.as_of}`)),
      muted("Intervention " + spec.intervention_id),
      muted("Target deals · " + spec.target_deal_ids.join(", ")),
      muted("Comparison rule · " + spec.comparison_rule),
      muted("Registered by " + spec.created_by),
      el("pre", {}, JSON.stringify({ comparison_deal_ids: spec.comparison_deal_ids,
        measurements: measurements.map(m => ({ snapshot_id: m.snapshot_id, cells: m.result.cells,
          configuration: m.result.configuration, drift: m.result.drift })) }, null, 1))),
    status !== "current" || legacy ? "" : measurements.length
      ? (source === "walkthrough" ? "" : more("Evaluate another snapshot", evaluate())) : open());
}

function registerForm(data, done) {
  const usable = data.tasks.filter(t => !t.problem);
  const task = select(usable.map(t => [t.id, `${t.title} · attempt ${t.attempt}`]));
  const effective = input("text", "");
  effective.readOnly = true;
  const show = () => { effective.value = usable.find(t => t.id === task.value).effective_date; };
  task.onchange = show;
  show();
  const policy = select([["", "Choose what the deals changed to"], ...Object.entries(POLICIES)]);
  const deals = data.deals.map(checkbox);
  const description = el("textarea", { rows: "3", maxlength: "1500" });
  description.required = true;
  const days = input("number", data.defaults.followup_days);
  days.min = 30;
  days.max = 365;
  const chosen = () => deals.filter(d => d.box.checked).map(d => d.box.value);
  return form("Register measurement", [
    el("p", { class: "note" }, el("strong", {}, data.labels.attestation)),
    muted(data.labels.synthetic + " Deals, dates and windows are locked when saved."),
    field("Verified correction task", task),
    field("Effective date from its work report (UTC)", effective),
    field("Policy the deals changed to", policy),
    el("fieldset", { style: "border:0;padding:0;margin:0" },
      el("legend", { class: "label" }, "Deals that were changed and will be measured"), deals.map(d => d.node)),
    field("What changed", description),
    field("Follow-up days", days),
  ], "/api/outcomes/specs", () => {
    const t = usable.find(x => x.id === task.value);
    return { plan_id: data.plan_id, task_id: t.id, attempt: t.attempt, case_revision: data.case_revision,
      target_deal_ids: chosen(), changed_deal_ids: chosen(), effective_date: effective.value,
      change: "final_sale_policy_correction", new_policy: policy.value,
      change_description: description.value.trim(), followup_days: Number(days.value) };
  }, done);
}

export function outcomesPanel(planId, onChange) {
  const message = el("p", { role: "status", class: "small" });
  const content = el("div", { class: "column" });
  const panel = el("section", { class: "plan-entry column outcomes", "aria-label": "Outcome measurement" },
    el("h3", {}, "Outcome measurement"),
    muted("Orders before and after a verified correction, compared with unchanged Final Sale deals. " +
      "It reports what was observed, not what caused it."),
    message, content);

  // A save on the case page redraws the whole case, so the stages and next step follow.
  const saved = note => onChange ? onChange(note) : refresh(note);
  async function refresh(note = "") {
    message.textContent = "Loading measurements…";
    content.replaceChildren();
    try {
      const [data, snapshots] = await Promise.all([
        api("GET", "/api/outcomes?" + new URLSearchParams({ plan_id: planId })), api("GET", "/api/snapshots")]);
      message.textContent = note;
      const box = el("div", {});
      const open = () => {
        if (box.childNodes.length) box.replaceChildren();
        else box.replaceChildren(registerForm(data, saved));
      };
      const usable = data.tasks.some(t => !t.problem);
      content.replaceChildren(...[
        data.source_status === "source_changed" ? el("p", { class: "note" }, el("strong", {}, "Source changed. "),
          "Stored results are shown as they were recorded. Nothing new can be measured on this plan.") : "",
        ...data.specs.map((item, i) => specCard(item, i + 1, data.labels, snapshots, saved, data.source)).reverse(),
        data.specs.length ? "" : muted("No measurement is registered for this plan."),
        usable && role() === "analyst" ? group(button(data.specs.length ? "New specification" : "Set up measurement", open))
          : data.source_status === "source_changed" ? ""
          : muted(data.tasks.length ? "No verified task can anchor a measurement. " +
              data.tasks.map(t => `${t.title}: ${t.problem}`).join(" ")
            : "Verify the correction task in this plan before registering a measurement."),
        box,
      ].filter(Boolean));
    } catch (e) {
      message.textContent = e.message;
      content.replaceChildren(button("Retry measurements", () => refresh()));
    }
  }
  refresh();
  return panel;
}
