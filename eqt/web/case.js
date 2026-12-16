import { plansPanel } from "./plans.js";
import { outcomesPanel } from "./outcomes.js";
import { TONES } from "./journey.js";
import { guide } from "./guide.js";
import { briefing, activity } from "./workspace.js";
// The case file: header, progress, overview, decision.
import { el, money, count, mark, figure } from "./ui.js";
import { api } from "./api.js";
import { role } from "./identity.js";
import { banner } from "./banner.js";
import { STATUS, CONFIG, cap } from "./queue.js";
import { investigation, communication, verification, chips, facts, block } from "./sections.js";
import { helpdeskPanel } from "./helpdesk.js";

const PARTS = [["overview", "Overview"], ["investigation", "Investigation"], ["decision", "Decision"],
  ["communication", "Communication"], ["verification", "Verification"], ["result", "Result"], ["plans", "Action plans"]];

function header(d) {
  const f = d.figures;
  const crumb = (href, text) => el("li", {}, el("a", { href }, text));
  const jump = ([id, label]) => {
    const b = el("button", { type: "button" }, label);
    b.addEventListener("click", () => {
      const target = document.getElementById(`part-${id}`);
      const folded = target.closest("details");
      if (folded) folded.open = true;
      target.scrollIntoView();
    });
    return b;
  };
  return el("div", { class: "case-head" },
    el("nav", { class: "crumbs", "aria-label": "Breadcrumb" }, el("ol", {},
      crumb("#overview", "Control Tower"), crumb("#queue", "Case queue"),
      d.merchant ? crumb(`#/health/${d.case.scope}`, "Merchant health") : "",
      el("li", { "aria-current": "page" }, f.scope_label))),
    el("h1", {}, f.scope_label),
    el("p", { class: "sub" }, `${d.case.title} · ${d.case.case_id}`),
    el("p", { class: "marks" }, mark(d.case.severity, `${cap(d.case.severity)} severity`), mark(...STATUS[d.case.status])),
    el("div", { class: "filters", role: "group", "aria-label": "Jump to a part of the case" },
      PARTS.filter(([id]) => (id !== "result" || (d.journey.plan_id && !d.journey.stages.length))
        && (id !== "plans" || d.case.case_id !== d.walkthrough_case || d.mode !== "walkthrough" || role() === "manager")).map(jump)));
}

function overviewPart(d) {
  const c = d.case, m = d.merchant, f = d.figures, v = c.verification;
  const who = m ? [["Internal ID", m.merchant_id], ["Name in dataset", m.merchant_name], ["Status", m.status],
    ["Quality trajectory", m.quality_trajectory]] : [["Scope", f.scope_label]];
  const orders = d.deals.reduce((n, x) => n + x.orders, 0);
  return el("div", { class: "grid three", id: "part-overview" },
    block(m ? "Merchant" : "Scope", facts([...who, ["Priority", `${c.priority} in the queue`], ["Severity", cap(c.severity)]])),
    el("section", { class: "card" }, el("h2", {}, "Exposure"),
      el("div", { class: "stack" },
        figure(f.basis, f.historical, money, "Historical, in the sample"),
        f.open ? figure("Exposure on open orders", f.open, money, "Orders not yet redeemed or refunded") : ""),
      el("p", { class: "small" }, f.open ? "Two separate measures. Do not add them. Neither is a guaranteed saving."
        : "Not a guaranteed saving.")),
    block("State", facts([
      ["Affected deals", d.deals.length ? `${d.deals.length} deals, ${count(orders)} orders` : count(c.action?.deal_ids.length ?? 0)],
      ["Configuration", mark(...CONFIG[v.configuration])],
      ["Customer outcome", d.journey.measured
        ? mark(TONES[d.journey.measured.verdict] || "idle", d.journey.measured.label + (d.journey.measured.synthetic ? " · synthetic" : ""))
        : mark("idle", cap(v.customer_outcome))],
    ]), el("p", { class: "small" }, d.journey.measured ? "See the measured result for its limits." : v.customer_outcome_note)));
}

function decision(d) {
  const c = d.case, a = c.action, p = c.approval;
  if (!a) return block("Recommended action", el("p", { class: "empty" }, "No action has been proposed for this case."));
  const left = block("Recommended action",
    el("p", {}, a.description),
    a.caveat ? el("p", { class: "note" }, a.caveat) : "",
    facts([["Internal owner", a.owner], ["New policy", a.new_policy || "none"],
      ["Approval needed because", p.reasons.join("; ") || "not required"]]),
    a.deal_ids.length ? el("h3", {}, "Affected deal IDs") : "",
    a.deal_ids.length ? chips(a.deal_ids.slice(0, 24)) : "",
    a.deal_ids.length > 24 || d.case.breach.value > a.deal_ids.length
      ? el("p", { class: "small" }, `Showing ${Math.min(24, a.deal_ids.length)}. The case stores ${count(a.deal_ids.length)} of ${count(c.breach.value)} breaching IDs.`) : "",
    c.draft ? el("h3", {}, "Merchant communication draft") : "",
    c.draft ? el("div", { class: "letter" }, el("b", {}, c.draft.subject), el("p", {}, c.draft.body),
      el("p", { class: "small" }, "The list of deal IDs is added when the email is sent.")) : "");
  return el("div", { class: "grid two" }, left, block("Human decision", humanPanel(d)));
}

// The record of the decision. The buttons live in the task card, in one place.
function humanPanel(d) {
  const p = d.case.approval;
  if (p.decision === "approved" || p.decision === "rejected") {
    return el("div", {}, mark(p.decision === "approved" ? "good" : "failed", cap(p.decision)),
      facts([["By", p.by], ["Deals covered", String(p.deal_ids.length)]]));
  }
  if (p.decision !== "pending") return el("p", { class: "empty" }, "This case needs no approval.");
  return el("p", { class: "empty" }, d.case.case_id !== d.walkthrough_case
    ? `Waiting for a decision. Decisions on this screen are enabled for ${d.walkthrough_case} only.`
    : "Waiting for the Operations Manager's decision.");
}

// On the demo case the task card is the way to act. The full plan controls stay available
// to the manager, folded away, and open for the analyst only when a task needs repair.
function plans(d, id) {
  const panel = () => plansPanel(d.mode, id, d.journey.plan_id);
  if (d.mode !== "walkthrough" || id !== d.walkthrough_case) return panel();
  const repair = d.journey.next?.key === "blocked" && role() === "analyst";
  // A ticket follow-up has no task card of its own, so everyone who may act on it gets the controls.
  const followup = d.helpdesk?.tickets.some(t => t.followup && !["verified", "cancelled"].includes(t.followup));
  if (!repair && !followup && role() !== "manager") return "";
  return el("details", { class: "advanced", ...((repair || followup) && { open: "open" }) },
    el("summary", {}, followup ? "Action plans: the ticket follow-up task and full controls"
      : "Action plans: full controls, for exceptions"), panel());
}

export async function casePage(id, refresh, message) {
  const d = await api("GET", `/api/cases/${encodeURIComponent(id)}/file`);
  // The task card says what was saved and who is next, so no separate banner is needed.
  const done = () => refresh();
  const part = (name, ...nodes) => el("div", { class: "part", id: `part-${name}` }, nodes);
  const mine = id === d.walkthrough_case;
  const note = message ? el("p", { class: "success", role: "status" }, message) : "";
  const evidence = [overviewPart(d), part("investigation", investigation(d)), part("decision", decision(d)),
    part("communication", communication(d)), part("verification", verification(d))];
  const result = d.journey.plan_id ? part("result", el("section", { class: "card plans" },
    outcomesPanel(d.journey.plan_id, done))) : "";
  const top = [header(d), banner(d.mode, refresh, { start: !mine }), note];
  const helpdesk = helpdeskPanel(d, done);
  if (!mine) return [...top, helpdesk, ...evidence, result, part("plans", plans(d, id))];
  // The guided case: the steps first, everything else one click away.
  return [...top, guide(d, done, result), helpdesk, activity(d, done),
    el("details", { class: "card folded" }, el("summary", {}, "Your briefing"), briefing(d)),
    el("details", { class: "folded all-evidence" }, el("summary", {}, "Full case evidence"),
      el("div", { class: "column" }, evidence)),
    part("plans", plans(d, id))];
}
