// Each person's own screen, the case briefing, the team activity and the workload.
// Everything is read from saved records; nothing here decides what is allowed.
import { api } from "./api.js";
import { el, money, count } from "./ui.js";
import { banner } from "./banner.js";
import { actor, role, signature, who, PEOPLE } from "./identity.js";

export const DEMO_CASE = "QC-CATALOG-01-M-928E726A";
const small = text => el("p", { class: "small" }, text);
const day = at => new Date(at).toLocaleDateString(undefined, { day: "numeric", month: "short" });
const when = at => at ? new Date(at).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
  : "time not saved";

export const avatar = (name, key) => el("span", { class: `avatar ${key || "system"}`, "aria-hidden": "true" }, name.slice(0, name === "EQT" ? 3 : 1));
const person = key => el("span", { class: "person" }, avatar(PEOPLE[key].name, key), el("span", {}, who(key)));

const WHY = {
  manager: "You approve what goes to the merchant and what gets recorded, and you watch the outcome.",
  analyst: "You handle the merchant's reply, record the correction and measure what happened after.",
  reviewer: "You check the correction independently. You cannot verify work you recorded.",
  operator: "You carry out approved tasks and record the evidence.",
  admin: "You manage access. Business decisions belong to other roles.",
};
const DUTY = {
  operator: () => "Start approved tasks, report what was done and attach evidence. Someone else verifies it.",
  admin: () => "Accounts are managed from the server's command line. You take no approval or verification decisions.",
  manager: () => "Approve or reject the first action, then the correction task. Nothing is sent or recorded without your decision.",
  analyst: () => "Read what the merchant answered. Record only what was reported as corrected, with evidence. Then set up the measurement and run the follow-up. The investigation ran automatically; you do not repeat it.",
  reviewer: d => `Compare the recorded change and its evidence with the merchant's reply. The test: ${d.journey.correction?.criterion || "a second person checks every listed deal against the reply."} If you accept, Alex sets up the measurement. If you reject, it returns to Alex and Dana approves the new attempt.`,
};

const part = (title, ...nodes) => el("div", {}, el("h3", {}, title), nodes);
const source = (label, text) => el("li", {}, el("span", { class: "tag" }, label), " ", text);

function discovered(d) {
  const sum = key => d.deals.reduce((n, x) => n + x[key], 0);
  const verdicts = d.case.hypotheses.map(h => h.verdict);
  const n = v => verdicts.filter(x => x === v).length;
  const facts = [
    source("Calculated by EQT", `${money(sum("refunded_usd"))} refunded and ${count(sum("contacts"))} support contacts on these deals. This is an association, not proof of cause.`),
    source("Calculated by EQT", n("supported") ? `${n("supported")} of ${verdicts.length} possible causes is supported by the data.`
      : `No cause is established: of ${verdicts.length} possible causes, ${n("refuted")} are refuted and ${n("inconclusive")} inconclusive.`),
  ];
  if (d.reply?.loaded) facts.push(source("AI reading · cached", `The merchant's reply reports ${d.reply.counted.length} deals changed. ${d.reply.reading.commitment_summary}`));
  const failed = d.memory.find(s => s.section === "What failed")?.entries[0];
  if (failed) facts.push(source("Merchant memory", `${failed} A note, not proof that anything was corrected.`));
  const ai = d.ai.results.filter(r => r.narrative.rationale || r.narrative.fix);
  return [el("ul", { class: "findings" }, facts),
    ai.length ? el("details", {}, el("summary", {}, "AI interpretation from the saved run"),
      ai.map(r => el("p", {}, r.narrative.rationale || r.narrative.fix)),
      small(`Written by Gemini (${ai[0].model.replace("gemini/", "")}) during run ${d.ai.run}. Shown from the saved output; no new AI call is made. It is an interpretation, not a verified fact.`)) : ""];
}

function nextText(d, me) {
  const next = d.journey.next, steps = d.journey.steps;
  if (!next || next.key === "start") return "Start the practice copy. Dana then decides on the recommended action.";
  if (!next.role) {
    const m = d.journey.measured;
    return next.detail + (m ? ` Result: ${m.label.toLowerCase()}${m.synthetic ? ", on invented follow-up data" : ""}.` : "");
  }
  if (next.role !== me) return `${who(next.role)} has the next step: ${next.title.toLowerCase()}. You have nothing to do right now.`;
  const after = steps.slice(steps.findIndex(s => s.state === "now") + 1).find(s => s.state === "later");
  return !after ? "This is the last step in the demo."
    : after.role === me ? `It stays with you: ${after.label.toLowerCase()}.`
      : `Then ${who(after.role)} takes over: ${after.label.toLowerCase()}. You will have nothing to do until it comes back.`;
}

// The signal is what was found; this adds where it stands now.
function since(d) {
  if (!d.reply?.loaded) return "";
  const verified = d.journey.stages.find(s => s.key === "correct")?.done;
  return el("p", {}, `Since then the merchant reported ${d.confirmed.length} deals changed`
    + (verified ? ", independently verified" : ", not yet verified") + `. ${d.remaining.length} are still Final Sale.`);
}

export function briefing(d) {
  const me = role(), m = d.merchant, f = d.figures;
  const mine = d.journey.steps.filter(s => s.role === me);
  const orders = d.deals.reduce((n, x) => n + x.orders, 0);
  return el("section", { class: "card brief", "aria-label": "Case briefing" },
    el("div", { class: "greet" }, avatar(PEOPLE[me].name, me),
      el("div", {}, el("h2", {}, `Briefing for ${PEOPLE[me].name}`), small(`${PEOPLE[me].title}. ${WHY[me]}`))),
    el("div", { class: "grid two" },
      el("div", { class: "column" },
        part("What happened?", el("p", {}, `${d.deals.length} deals from ${m.merchant_name} (${m.merchant_id}) were found marked Final Sale, so customers cannot get refunds. The data flags that as a mistake.`), since(d)),
        part("Why does it matter?", el("p", {}, `${count(orders)} orders are affected. Estimated historical exposure is ${money(f.historical.value)}`
          + (f.open ? `, and ${money(f.open.value)} sits on orders still open` : "") + ". These are estimates, not savings.")),
        part("What did EQT discover?", discovered(d), small("Source data is synthetic."))),
      el("div", { class: "column" },
        part("Your responsibility", el("p", {}, DUTY[me](d))),
        part("Your steps", mine.length
          ? el("ol", { class: "mysteps" }, mine.map(s => el("li", { class: s.state },
            el("span", {}, s.label), el("small", {}, { done: "Done", now: "Your turn", later: "Later", skipped: "Not needed" }[s.state]))))
          : small("You get your steps when the practice copy starts.")),
        part("What happens next?", el("p", {}, nextText(d, me))))));
}

export function activity(d, refresh) {
  const next = d.journey.next;
  const item = x => el("li", { class: x.kind }, avatar(x.who, x.role),
    el("div", {}, el("p", {}, el("b", {}, x.title ? `${x.who} · ${x.title}` : x.who),
      el("span", { class: "small" }, ` · ${x.kind === "system" ? "from the saved data" : when(x.at)}`)),
    el("p", {}, x.kind === "note" ? el("span", { class: "tag" }, "Internal note") : x.did, x.kind === "note" ? ` ${x.result}` : ""),
    x.kind !== "note" && x.result ? small(x.result) : ""));
  const pending = next?.role ? el("li", { class: "pending" }, avatar(PEOPLE[next.role].name, next.role),
    el("div", {}, el("p", {}, el("b", {}, `Now with ${who(next.role)}`)),
      el("p", {}, `Waiting: ${next.title.toLowerCase()}.`))) : "";
  return el("section", { class: "card plans", "aria-label": "Team activity" },
    el("h2", {}, "Team activity"),
    el("ol", { class: "timeline" }, d.journey.timeline.map(item), pending),
    d.mode !== "walkthrough" ? small("Notes open with the practice copy.") : role() === "admin" ? "" : noteForm(d, refresh));
}

// Kept beside the case for colleagues. Never part of what a merchant receives.
function noteForm(d, refresh) {
  const box = el("textarea", { rows: "2", maxlength: "500" });
  const error = el("p", { class: "problem", role: "alert" });
  const send = el("button", { type: "submit", class: "btn" }, "Add note");
  const request = crypto.randomUUID();
  const form = el("form", { class: "column note-form" },
    el("label", { class: "label" }, "Internal note for the team (never sent to the merchant)", box),
    small("Write @Dana, @Alex or @Rita to put it on their workspace."), signature(), error,
    el("div", { class: "actions" }, send));
  form.onsubmit = async event => {
    event.preventDefault();
    if (!box.value.trim()) { box.focus(); return; }
    send.disabled = true;
    try {
      await api("POST", `/api/cases/${d.case.case_id}/notes`, { by: actor(), text: box.value.trim(), request_id: request });
      await refresh();
    } catch (e) {
      error.textContent = `That did not work: ${e.message}`;
      send.disabled = false;
    }
  };
  return form;
}

const due = item => item.due ? ` · task deadline ${day(item.due)}` : "";

export async function workspacePage(refresh, message) {
  const [team, d, overview] = await Promise.all([
    api("GET", "/api/team"), api("GET", `/api/cases/${DEMO_CASE}/file`), api("GET", "/api/overview")]);
  const me = role(), label = id => overview.queue.find(r => r.case_id === id)?.scope_label || id.replace("QC-HEALTH-01-", "Health · ");
  const mine = team.items.filter(i => i.role === me && i.here);
  const elsewhere = team.items.filter(i => i.role === me && !i.here);
  const others = team.items.filter(i => i.role !== me && i.here);
  const done = d.journey.timeline.filter(x => x.kind === "action" && x.role === me);
  const mentions = d.journey.timeline.filter(x => x.kind === "note" && x.mentions.includes(me));
  const card = (title, ...nodes) => el("section", { class: "card plans", "aria-label": title }, el("h2", {}, title), nodes);

  const todo = (i, n) => el("li", {},
    el("div", {}, el("b", {}, i.title), small(`${label(i.case_id)}${due(i)}`), i.detail ? small(i.detail) : ""),
    el("a", { class: "btn" + (n === 0 ? " primary" : ""), href: i.href }, i.kind === "escalation" ? "Open escalation" : "Open task"));
  const needs = team.mode === "recorded"
    ? card("Needs you now", el("p", {}, "Nothing yet. Start the practice copy above to get your own tasks. It replays saved AI output and sends nothing."))
    : card("Needs you now", mine.length ? el("ul", { class: "work" }, mine.map(todo))
      : el("p", {}, "Nothing. Your part is up to date."));

  return [
    el("div", { class: "greet hello" }, avatar(PEOPLE[me].name, me),
      el("div", {}, el("h1", {}, `Welcome, ${PEOPLE[me].name}`), small(`${PEOPLE[me].title} · your workspace`))),
    banner(d.mode, refresh), message ? el("p", { class: "success", role: "status" }, message) : "",
    needs,
    briefing(d),
    el("div", { class: "grid two" },
      card("Waiting on colleagues", others.length ? el("ul", { class: "work" }, others.map(i => el("li", {},
        el("div", {}, person(i.role), small(`${i.title} · ${label(i.case_id)}${due(i)}`)),
        el("a", { href: i.href }, "View"))))
        : small("No one else has an open task.")),
      card("Completed by you", done.length ? el("ul", { class: "work" }, done.map(x => el("li", {},
        el("div", {}, el("b", {}, x.did), small(`${label(DEMO_CASE)} · ${when(x.at)}`), x.result ? small(x.result) : ""))))
        : small("Nothing yet."))),
    mentions.length ? card("Notes that mention you", el("ul", { class: "work" }, mentions.map(x => el("li", {},
      el("div", {}, el("b", {}, `${x.who}: `), x.result, small(when(x.at))), el("a", { href: `#/case/${DEMO_CASE}` }, "Open case"))))) : "",
    elsewhere.length ? card("Also awaiting a manager", small("These cases need a decision, but deciding them is not enabled in this demo."),
      el("ul", { class: "work" }, elsewhere.map(i => el("li", {},
        el("div", {}, el("b", {}, label(i.case_id)), small(i.detail)), el("a", { href: i.href }, "View case"))))) : "",
  ].filter(Boolean);
}

export function workload(team) {
  return el("section", { class: "card plans", "aria-label": "Team workload" },
    el("h2", {}, "Team workload"),
    el("ul", { class: "work" }, ["manager", "analyst", "reviewer"].map(key => {
      const open = team.items.filter(i => i.role === key);
      const blocked = open.filter(i => !i.here).length;
      return el("li", {}, person(key), el("span", {}, `${open.length - blocked} open`
        + (blocked ? ` · ${blocked} not enabled in this demo` : "")));
    })),
    small(team.mode === "walkthrough" ? "Counted from case, task and escalation records." : "The saved run. Start the practice copy to assign the demo case."));
}
