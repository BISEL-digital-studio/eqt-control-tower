// The case as five numbered steps. Text and layout only: every status comes from the
// server's reading of the saved records, and every button is the task card's own.
import { el, money, count } from "./ui.js";
import { nextStep, resultCard } from "./journey.js";
import { role, who, PEOPLE } from "./identity.js";

const small = text => el("p", { class: "small" }, text);
const list = items => el("ul", {}, items.map(x => el("li", {}, x)));
const block = (title, ...nodes) => el("div", { class: "g-block" }, el("h4", {}, title), nodes);
const fold = (title, ...nodes) => el("details", {}, el("summary", {}, title), nodes);
const missing = "Not recorded";

function status(stage, me) {
  if (stage.state === "active") return stage.role === me ? "Your turn" : `Waiting for ${PEOPLE[stage.role].name}`;
  return { done: "Completed", blocked: "Blocked", not_started: "Not started", inconclusive: "Inconclusive" }[stage.state];
}
const owner = stage => stage.role ? who(stage.role) : stage.key === "correct" ? "Alex, Dana and Rita" : "EQT, automatically";

// One source of evidence: what it shows and, as important, what it does not.
const proof = (source, shows, not, ...more) => el("li", {},
  el("b", {}, source), el("span", {}, `Shows: ${shows}`), el("span", {}, `Does not show: ${not}`), more);
const evidence = (...items) => block("Evidence to analyse", el("ul", { class: "proofs" }, items.filter(Boolean)));
const record = rows => fold("Decision record", el("dl", { class: "g-record" },
  rows.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v || missing)])));

function dealTable(d) {
  const reported = d.reply?.loaded, verified = d.journey.stages.find(s => s.key === "correct").state === "done";
  return fold(`Deal by deal (${d.deals.length})`, el("ul", { class: "deals" }, d.deals.map(x => el("li", {},
    el("b", {}, x.deal_id), el("span", {}, `${count(x.orders)} orders · ${money(x.refunded_usd)} refunded · ${count(x.contacts)} contacts`),
    el("span", { class: "tag" }, !reported ? "Flagged Final Sale" : x.confirmed ? (verified ? "Correction verified" : "Reported changed") : "Still Final Sale")))));
}

const CONTENT = {
  detect: d => ({
    goal: "Find where a quality standard is breached.",
    context: `${d.deals.length} deals from ${d.merchant.merchant_name} are marked Final Sale by mistake. The standard allows none.`,
    proof: evidence(proof("Deals data, synthetic", "which deal IDs carry the wrong flag.", "why the flag was set.",
      fold("Deal IDs and query", small(d.case.breach.breaching_ids.join(", ")), el("pre", {}, d.case.breach.sql)))),
    ask: ["Do these deals belong to this merchant?", "Is this the right standard for the problem?"],
    act: "Nothing. EQT does this automatically.",
    criteria: "The breach is measured against the standard and a case exists.",
    handover: "The investigation runs on the same records.",
  }),
  investigate: d => {
    const sum = key => d.deals.reduce((n, x) => n + x[key], 0);
    const ai = d.ai.results.filter(r => r.narrative.rationale || r.narrative.fix);
    const open = d.case.hypotheses.every(h => h.verdict !== "supported");
    return {
      goal: "Measure the impact and test possible causes.",
      context: `${count(sum("orders"))} orders are affected. ` + (open
        ? "No cause is established. That does not block the decision, and no one is assigned to find it."
        : "At least one possible cause is supported."),
      proof: evidence(
        proof("Calculated by EQT from synthetic orders", `${money(sum("refunded_usd"))} refunded and ${count(sum("contacts"))} contacts on these deals.`,
          "that the flag caused them.", dealTable(d)),
        proof("Cause tests, calculated by EQT", `${d.case.hypotheses.filter(h => h.verdict === "refuted").length} of ${d.case.hypotheses.length} possible causes are refuted.`,
          "what the cause is.", fold("Each test", list(d.case.hypotheses.map(h => `${h.statement} — ${h.verdict}`)))),
        ai.length ? proof(`Gemini interpretation, saved from run ${d.ai.run}`, "one reading of the facts above.",
          "a verified fact. No new AI call is made.", fold("Read it", ai.map(r => el("p", {}, r.narrative.rationale || r.narrative.fix)))) : null),
      ask: ["Is any cause supported, or only an association?", "Is it reasonable to act without a known cause?"],
      act: "Nothing to record. Read it before deciding.",
      criteria: "Each possible cause is marked supported, refuted or inconclusive.",
      handover: "Dana decides on the recommended action.",
    };
  },
  decide: (d, me) => {
    const a = d.case.action, p = d.case.approval, decided = p.decision === "approved" || p.decision === "rejected";
    return {
      goal: "Decide whether to act and write to the merchant.",
      context: `Recommendation: ${a.description}`,
      risk: a.caveat,
      proof: evidence(
        proof("Exposure, estimated by EQT", `${money(d.figures.historical.value)} associated with these deals in the sample.`, "money that acting would save."),
        d.case.draft ? proof("Draft email, written by AI", "what the merchant would be asked.", "anything sent. It stays in a local outbox.",
          fold("Read the draft", el("b", {}, d.case.draft.subject), el("p", {}, d.case.draft.body))) : null),
      ask: ["Are these the right deals?", "Is the email appropriate for this merchant?", "Is acting without a known cause acceptable?"],
      act: me === "manager" && !decided ? "Approve or reject." : decided ? "Already decided." : "Nothing. Dana decides.",
      criteria: "An approval or a rejection is recorded under a name.",
      handover: "If approved, Alex reads the merchant's reply. If rejected, the case stops and nothing is sent.",
      record: [["Decision", decided ? `${p.decision} by ${p.by}` : "Not decided yet"],
        ["Rationale", "Unavailable: this decision stores no written reason."],
        ["Recorded action", d.emails.length ? "First email placed in the local outbox." : "Nothing sent."]],
    };
  },
  correct: (d, me) => {
    const t = d.journey.record.task || {}, loaded = d.reply?.loaded;
    const steps = d.journey.steps.filter(s => ["reply", "submit_task", "approve_task", "record", "verify"].includes(s.key));
    const ask = {
      manager: ["Is the task limited to the deals the merchant confirmed?"],
      analyst: ["Which deals does the reply name, and which are held back?", "What record shows the change, and from what date?"],
      reviewer: ["Is every recorded deal named in the merchant's reply?", "Does the evidence show the change itself?", "Is anything listed that the reply does not name?"],
    };
    return {
      goal: "Get the confirmed deals corrected and have a second person check it.",
      context: loaded ? `The merchant reports ${d.confirmed.length} deals changed and holds ${d.remaining.length}.`
        : "The first email is in the local outbox. The merchant's reply has not been read yet.",
      parts: steps.length ? el("ol", { class: "substeps" }, steps.map(s => el("li", { class: s.state },
        el("span", {}, s.label), el("small", {}, `${PEOPLE[s.role].name} · ${{ done: "Done", now: "Now", later: "Later", skipped: "Not needed" }[s.state]}`)))) : "",
      proof: evidence(
        loaded ? proof("Merchant reply, seeded and simulated", "what the merchant says they changed, and why the rest is held.",
          "that any change is live.", fold("Read the reply", el("pre", { class: "body" }, d.reply.text))) : null,
        loaded ? proof("AI reading of the reply, cached", `${d.reply.counted.length} approved deals are named as changed.`,
          "that the change happened.", dealTable(d)) : null,
        t.evidence ? proof("Recorded by the analyst", `${t.execution_notes} Reference: ${t.evidence}`, "an independent check.") : null,
        t.verification_result ? proof("Independent verification", `${t.verifier}: ${t.verification_evidence}`, "that refunds or contacts changed.") : null),
      ask: ask[me] || ["Whose turn is it, and what is still open?"],
      act: d.journey.next.role === me ? `${d.journey.next.title}.` : d.journey.stages[3].state === "done" ? "Done."
        : d.journey.next.role ? `Nothing now. ${PEOPLE[d.journey.next.role].name}: ${d.journey.next.title.toLowerCase()}.` : "Nothing now.",
      criteria: "The task is approved, the change is recorded with evidence and a date, and someone else verifies it. "
        + (t.criterion || ""),
      handover: "If Rita accepts, Alex sets up the measurement. If Rita rejects, Alex reopens it and Dana approves the new attempt.",
      record: [["Task approval", t.approved_by ? `Approved by ${t.approved_by}. No written reason is stored.`
        : t.rejected_by ? `Rejected by ${t.rejected_by}` : "Not approved yet"],
        ["Work recorded", t.execution_notes ? `${t.reporter}: ${t.execution_notes}` : ""],
        ["Effective date", t.effective_date], ["Evidence reference", t.evidence],
        ["Verification", t.verification_result ? `${t.verification_result} · ${t.verifier}: ${t.verification_evidence}` : "Not verified"],
        ["Attempt", t.attempt ? String(t.attempt) : ""],
        ["Returned earlier", d.journey.record.returned.map(x => `${x.by}: ${x.reason}`).join(" · ") || "Never"]],
    };
  },
  measure: (d, me) => {
    const m = d.journey.measured;
    return {
      goal: "See whether refunds and contacts changed after the correction, compared with deals left unchanged.",
      context: `Only verified corrected deals are measured. ${d.case.verification.remaining_breaches ?? d.case.breach.breaching_ids.length} deals are still Final Sale.`,
      proof: evidence(proof("Follow-up orders, invented for this demo", "how the measurement method reads a change.",
        "a real improvement, its cause, or any saving.")),
      ask: ["From what date did the change take effect?", "Is there enough follow-up to judge?", "Are the unresolved deals left out?"],
      act: m && m.verdict !== "pending" ? "Done." : me === "analyst" && d.journey.stages[4].state === "active" ? "Set up the measurement, then run the follow-up." : "Nothing now.",
      criteria: "What is measured is locked first, then a follow-up is evaluated.",
      handover: "Dana reviews the result. The case stays open while deals remain Final Sale.",
      record: [["Result", m ? `${m.label}${m.synthetic ? " · synthetic data" : ""}` : "Pending: nothing measured yet"],
        ["Deals measured", m ? String(m.deals) : ""],
        ["Unresolved deals", String(d.case.verification.remaining_breaches ?? d.case.breach.breaching_ids.length)]],
    };
  },
};

// Four different kinds of "done", so none is mistaken for another.
function standing(d, me) {
  const stage = key => d.journey.stages.find(s => s.key === key);
  const mine = d.journey.steps.filter(s => s.role === me);
  const m = d.journey.measured, verified = stage("correct").state === "done";
  const resolved = d.case.status === "config_verified" && !d.remaining.length;
  const part = !mine.length ? "Starts with the practice copy" : d.journey.next.role === me ? "Waiting on you"
    : mine.every(s => s.state === "done" || s.state === "skipped") ? "Complete" : "Nothing right now";
  const facts = [["Your part", part], ["Correction", verified ? "Verified" : "Not verified"],
    ["Outcome", m ? `${m.label}${m.synthetic ? " · synthetic" : ""}` : "Not measured"],
    ["Whole case", resolved ? "Resolved" : "Not resolved"]];
  const open = d.remaining.length
    ? el("p", { class: "unassigned" }, el("b", {}, `${d.remaining.length} deals still Final Sale`), ` (${d.remaining.join(", ")}). Owner: `,
      el("b", {}, "Unassigned"), verified ? "." : `. The other ${d.confirmed.length} are reported changed but not yet verified.`)
    : "";
  return [el("dl", { class: "standing" }, facts.map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, v)))), open];
}

const HOME = { decide: "decide", stopped: "decide", reply: "correct", submit_task: "correct", approve_task: "correct", record: "correct",
  verify: "correct", redo: "correct", blocked: "correct", specify: "measure", followup: "measure", done: "measure" };

export function guide(d, done, result) {
  const me = role(), stages = d.journey.stages, n = d.journey.next;
  const current = HOME[n.key] || null; // the saved run has no current step of its own
  // A step that ended in a "no" says so; it is not shown as completed work.
  const refused = s => (s.key === "decide" && d.case.approval.decision === "rejected")
    || (s.key === "correct" && d.journey.record.task?.status === "rejected");
  const says = s => refused(s) ? "Rejected" : status(s, me);
  const buttons = [], panels = [];
  const show = key => stages.forEach((s, i) => {
    panels[i].hidden = s.key !== key;
    buttons[i].setAttribute("aria-expanded", String(s.key === key));
  });
  stages.forEach((s, i) => {
    const b = el("button", { type: "button", class: `${refused(s) ? "blocked" : s.state}${s.key === current ? " current" : ""}`, "aria-controls": `step-${s.key}` },
      el("b", {}, refused(s) ? "✕" : s.state === "done" ? "✓" : String(i + 1)), el("span", {}, s.title),
      el("small", { class: "status" }, says(s)), el("small", {}, s.role ? PEOPLE[s.role].name : s.key === "correct" ? "Team" : "EQT"));
    b.onclick = () => show(s.key);
    buttons.push(b);
    const c = CONTENT[s.key](d, me);
    const finished = d.journey.timeline.filter(x => x.kind === "action" && (s.key === "decide" ? /^(Approved|Rejected) the (correction$|action)/.test(x.did)
      : s.key === "correct" ? x.did === "Verified the correction" : s.key === "measure" && /follow-up/.test(x.did))).at(-1);
    panels.push(el("div", { class: "g-panel", id: `step-${s.key}` },
      el("h3", {}, `Step ${i + 1}. ${s.title}`),
      small(`${says(s)} · ${owner(s)}` + (finished ? ` · ${finished.did} by ${finished.who}${finished.at ? `, ${new Date(finished.at).toLocaleString()}` : ""}` : "")),
      s.key === current ? nextStep(d, done) : "",
      // Once there is a result, the method and every number stay one click away.
      s.key === "measure" ? [resultCard(d.journey.measured),
        d.journey.measured && result ? fold("How it was measured: numbers and limits", result) : result] : "",
      el("div", { class: "g-grid" },
        el("div", {},
          block("Objective", el("p", {}, c.goal)), block("Context", el("p", {}, c.context), c.risk ? el("p", { class: "note" }, c.risk) : ""),
          c.parts || "", c.proof),
        el("div", {},
          block("Questions to consider", list(c.ask)), block("Required action", el("p", {}, c.act)),
          block("Done when", el("p", {}, c.criteria)), block("Handover", el("p", {}, c.handover)),
          c.record ? record(c.record) : ""))));
  });
  const view = el("section", { class: "card guide plans", "aria-label": "Case progress" },
    el("h2", {}, "Case progress"),
    standing(d, me),
    n.key === "start" ? nextStep(d, done) : "",
    el("ol", { class: "guide-steps" }, buttons.map(b => el("li", {}, b))),
    panels);
  show(current || "decide");
  return view;
}
