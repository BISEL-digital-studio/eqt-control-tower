// The case story: whose turn it is, what each person has done and what was measured.
// Every button calls the same commands as Action plans, so every rule still applies.
import { api } from "./api.js";
import { el, mark, percent } from "./ui.js";
import { actor, role, signature, who } from "./identity.js";

const small = text => el("p", { class: "small" }, text);
export const TONES = { improved: "good", worsened: "failed", inconclusive: "idle", insufficient: "medium",
  pending: "waiting", unknown: "medium", not_observed: "high", conflicting: "high", indeterminate: "medium" };
const jump = part => document.getElementById(`part-${part}`)?.scrollIntoView();

export function resultCard(measured) {
  if (!measured) return "";
  const rates = measured.rates.map(r => el("div", { class: "figure" },
    el("div", { class: "sub" }, r.label + " on corrected deals"),
    el("b", {}, `${percent(r.before)} → ${percent(r.after)}`)));
  return el("section", { class: "card result", "aria-label": "Measured result" },
    el("h2", {}, "Measured result"),
    el("div", { class: "marks" }, mark(TONES[measured.verdict] || "idle", measured.label),
      measured.synthetic ? mark("high", "Synthetic data") : ""),
    el("p", { class: "lede" }, `${measured.deals} corrected deals measured. ${measured.open} deals are still Final Sale.`),
    rates.length ? el("div", { class: "grid two" }, rates) : "",
    small(measured.synthetic
      ? "Invented follow-up orders. This shows how measurement works, not that EQT reduced refunds or contacts."
      : "An observed change against comparison deals. It does not show what caused it."));
}

function field(label, attrs = {}) {
  const control = el(attrs.rows ? "textarea" : "input", { maxlength: attrs.rows ? "1500" : "60", ...attrs });
  control.required = true;
  if (attrs.value) control.value = attrs.value;
  return { control, node: el("label", { class: "label" }, label, control), get: () => control.value.trim() };
}

// One click, one decision. It runs the underlying commands in order and can be resumed:
// each command is sent only if the task's current status allows it.
function action(fields, buttons) {
  const error = el("p", { class: "problem", role: "alert" });
  const nodes = buttons.map(([label, run, primary]) => {
    const b = el("button", { type: "button", class: primary ? "btn primary" : "btn" }, label);
    b.onclick = async () => {
      const missing = fields.find(f => !f.get());
      if (missing) {
        error.textContent = "Fill in every field. It is saved with your name.";
        missing.control.focus();
        return;
      }
      error.textContent = "";
      for (const x of nodes) x.disabled = true;
      b.textContent = "Saving…";
      try {
        await run();
      } catch (e) {
        error.textContent = `That did not work: ${e.message}`;
        for (const x of nodes) x.disabled = false;
        b.textContent = label;
      }
    };
    return b;
  });
  return el("div", { class: "column" }, fields.map(f => f.node), signature(), error,
    el("div", { class: "actions" }, nodes));
}

async function currentTask(correction) {
  const plan = (await api("GET", "/api/plans/" + correction.plan_id)).plan;
  return { plan, task: plan.tasks.find(t => t.id === correction.task_id) };
}

async function command(state, name, reason, extra = {}) {
  state.plan = await api("POST", `/api/plans/${state.plan.id}/commands`, { action: name, actor: actor(), reason,
    task_id: state.task.id, version: state.plan.version, request_id: crypto.randomUUID(), ...extra });
  state.task = state.plan.tasks.find(t => t.id === state.task.id);
}

function decideForm(d, done) {
  const send = approve => async () => {
    await api("POST", `/api/cases/${d.case.case_id}/decision`, { approve, by: actor() });
    await done();
  };
  return [action([], [["Approve and send first email", send(true), true], ["Reject", send(false), false]])];
}

function replyForm(d, done) {
  async function run() {
    await api("POST", `/api/cases/${d.case.case_id}/reply`, { simulated: true, by: actor() });
    await done();
  }
  return [small("Loads the seeded reply. Confirmed deals are re-checked and a follow-up goes to the local outbox."),
    action([], [["Load simulated reply", run, true]])];
}

function submitForm(d, done) {
  const c = d.journey.correction;
  async function run() {
    let state;
    if (c.plan_id) state = await currentTask(c);
    else {
      const url = "/api/plans?" + new URLSearchParams({ source: d.journey.source, case_id: d.case.case_id });
      const data = await api("GET", url);
      const plan = await api("POST", "/api/plans", { source: d.journey.source, case_id: d.case.case_id,
        revision: data.revision, plan: c.plan, actor: actor(), request_id: crypto.randomUUID(),
        tasks: [{ ...c.task, due_at: new Date(Date.now() + c.hours * 3600000).toISOString() }] });
      state = { plan, task: plan.tasks[0] };
      c.plan_id = plan.id; // a retry continues this plan instead of adding another
      c.task_id = state.task.id;
    }
    if (["draft", "reopened"].includes(state.task.status)) await command(state, "submit", "Submitted from the case page.");
    await done();
  }
  return [el("p", {}, `Confirmed by the merchant: ${c.deals.join(", ")}.`),
    action([], [["Submit for approval", run, true]])];
}

function approveForm(d, done) {
  const c = d.journey.correction;
  async function run() {
    const state = await currentTask(c);
    await command(state, "approve", "Approved from the case page.");
    await done();
  }
  return [el("p", {}, `Confirmed by the merchant: ${c.deals.join(", ")}.`),
    action([], [["Approve correction task", run, true]])];
}

function recordForm(d, done) {
  const c = d.journey.correction;
  const day = field("Date the change took effect (simulated, UTC)", { type: "date", value: "2026-04-01" });
  const what = field("What was changed", { rows: "2",
    value: `Final Sale removed from ${c.deals.length} confirmed deals: ${c.deals.join(", ")}.` });
  const proof = field("Evidence or record reference", { rows: "2" });
  async function run() {
    const state = await currentTask(c);
    if (state.task.status === "approved") await command(state, "start", "Started from the case page.");
    if (state.task.status === "in_progress") {
      await command(state, "report", what.get(), { effective_at: `${day.get()}T12:00:00Z` });
    }
    if (state.task.status === "reported") await command(state, "evidence", proof.get());
    await done();
  }
  return [small("Simulated. No catalog or configuration is changed."),
    action([day, what, proof], [["Record correction", run, true]])];
}

function verifyForm(d, done) {
  const c = d.journey.correction;
  const finding = field("What you checked and what you found", { rows: "3" });
  const finish = name => async () => {
    const state = await currentTask(c);
    if (name === "verify" && state.task.status === "submitted") await command(state, "review", finding.get());
    await command(state, name, finding.get());
    await done();
  };
  const box = el("div", {});
  currentTask(c).then(({ task }) => box.replaceChildren(
    el("p", {}, `Recorded by ${task.reporter}: ${task.execution_notes}`),
    el("p", {}, `Evidence: ${task.evidence}`),
    small("Check: " + task.criterion)))
    .catch(e => box.replaceChildren(small(e.message)));
  return [box, action([finding], [["Verify correction", finish("verify"), true],
    ["Fail verification", finish("fail"), false]])];
}

// A returned correction: the same reopen command as Action plans, with the task unchanged.
function reopenForm(d, done) {
  const c = d.journey.correction, returned = d.journey.record.returned.at(-1);
  const why = field("What you will do differently", { rows: "2" });
  async function run() {
    const state = await currentTask(c);
    const { title, description, owner, priority, criterion } = state.task;
    await command(state, "reopen", why.get(), { task: { title, description, owner, priority, criterion,
      due_at: new Date(Date.now() + c.hours * 3600000).toISOString() } });
    await done();
  }
  const rejected = d.journey.record.rejected;
  return [rejected ? el("p", {}, `${rejected.by} rejected it: ${rejected.reason}`)
    : returned ? el("p", {}, `${returned.by} returned it: ${returned.reason}`) : "",
    small("Reopening starts a new attempt. The earlier record stays in the history."),
    action([why], [["Reopen the correction", run, true]])];
}

const FORMS = { decide: decideForm, reply: replyForm, submit_task: submitForm, approve_task: approveForm, record: recordForm,
  verify: verifyForm, redo: reopenForm };
const LINKS = { specify: "Set up the measurement", followup: "Run the follow-up", blocked: "Open action plans" };
const card = (kind, tag, ...nodes) => el("section", { class: `card task ${kind} plans column`, "aria-label": "Your task" },
  el("p", { class: "tag" }, tag), nodes);

export function nextStep(d, done) {
  const n = d.journey.next;
  if (!n) return "";
  const me = role();
  if (n.key === "start") {
    const b = el("button", { type: "button", class: "btn primary" }, "Start walkthrough");
    b.onclick = async () => { await api("POST", "/api/walkthrough", { simulated: true }); await done(); };
    return card("mine", "Demo", el("h2", {}, n.title), el("p", {}, n.detail), el("div", { class: "actions" }, b));
  }
  if (n.role === me) {
    const link = LINKS[n.key] ? el("button", { type: "button", class: "btn primary" }, LINKS[n.key]) : "";
    if (link) link.onclick = () => jump(n.part);
    return card("mine", `Your task · ${who(me)}`, el("h2", {}, n.title), el("p", {}, n.detail),
      FORMS[n.key] ? FORMS[n.key](d, done) : el("div", { class: "actions" }, link));
  }
  const mine = d.journey.completed.filter(x => x.role === me).at(-1);
  const next = n.role
    ? el("p", {}, el("b", {}, `Next: ${who(n.role)}. `), n.title + ".")
    : el("p", {}, n.detail);
  return card(mine ? "complete" : "waiting", mine ? "Your part is complete" : "Nothing for you to do",
    mine ? [el("h2", {}, mine.did), el("p", {}, mine.result)] : el("h2", {}, n.title),
    next, el("p", {}, "No further action is required from you."), n.role ? el("p", { class: "small" }, "They sign in with their own account to continue.") : "");
}
