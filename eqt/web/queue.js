import { el, money, count, mark } from "./ui.js";
import { PEOPLE } from "./identity.js";

export const STATUS = {
  awaiting_approval: ["waiting", "Awaiting approval"], approved: ["progress", "Approved"],
  awaiting_reply: ["progress", "Awaiting reply"], partially_remediated: ["progress", "Partly corrected"],
  config_verified: ["good", "Configuration verified"], rejected: ["idle", "Rejected"], open: ["idle", "Open"],
};
export const CONFIG = { not_run: ["idle", "Not run"], failed: ["failed", "Failed"], passed: ["good", "Passed"] };
const FILTERS = [
  ["All", () => true],
  ["Awaiting approval", (r) => r.approval === "pending"],
  ["In progress", (r) => ["approved", "awaiting_reply", "partially_remediated"].includes(r.status)],
];
const figureText = (kpi, format) => kpi.value === null ? "withheld" : format(kpi.value);
export const cap = (s) => s[0].toUpperCase() + s.slice(1);

let chosen = 0; // the filter stays put while the user moves between screens

// Next step and owner, only from open work items and the case's own status.
function next(r, items) {
  const mine = items.filter(i => i.case_id === r.case_id);
  if (mine.length) {
    const [first] = mine, person = PEOPLE[first.role];
    const text = first.kind === "decision" || (first.role === "manager" && first.title.startsWith("Decide"))
      ? `Awaiting ${person.name}'s approval` : first.title;
    const notes = [first.here ? "" : "Decision not enabled in this demo", mine.length > 1 ? `${mine.length - 1} more open` : ""];
    return [text, `${person.name} · ${person.title}`, notes.filter(Boolean).join(" · ")];
  }
  const open = r.remaining?.value;
  const text = {
    awaiting_approval: "Waiting for an approval decision",
    approved: "Approved; no open task",
    awaiting_reply: "Waiting for the merchant's reply",
    partially_remediated: open ? `${count(open)} deals still need correction` : "Correction needs follow-up",
    config_verified: "No action: configuration verified",
    rejected: "No action: proposal rejected",
    open: "No action proposed",
  }[r.status];
  return [text, "", ""];
}

function row(r, items) {
  const cell = (label, content, cls = "") => el("td", { "data-label": label, class: cls }, el("div", {}, content));
  const [step, owner, note] = next(r, items);
  const tr = el("tr", { class: "link" },
    cell("Case", [el("a", { class: "scope open", href: `#/case/${r.case_id}`, title: r.case_id }, r.scope_label), el("div", { class: "small" }, r.title)]),
    cell("Priority", [mark(r.severity, cap(r.severity)), el("div", { class: "small" }, `Rank ${r.priority}`)]),
    cell("Financial impact", [el("div", { class: "scope" }, figureText(r.historical, money)),
      el("div", { class: "small" }, r.basis),
      r.open === null ? "" : el("div", { class: "small" }, `Open orders: ${figureText(r.open, money)}`)], "num"),
    cell("Progress", mark(...STATUS[r.status])),
    cell("Next action", [el("div", { class: "scope" }, step), note ? el("div", { class: "small" }, note) : ""]),
    cell("Owner", owner || el("span", { class: "small" }, "No one assigned")));
  tr.addEventListener("click", (event) => { if (!event.target.closest("a")) location.hash = `#/case/${r.case_id}`; });
  return tr;
}

export function queue(rows, items = []) {
  const body = el("tbody", {});
  const shown = el("p", { class: "small", role: "status" });
  const buttons = FILTERS.map(([label, keep]) => {
    const b = el("button", { type: "button", "aria-pressed": "false" }, `${label} (${rows.filter(keep).length})`);
    b.addEventListener("click", () => { chosen = FILTERS.findIndex((f) => f[0] === label); select(b, keep); });
    return b;
  });
  function select(button, keep) {
    for (const b of buttons) b.setAttribute("aria-pressed", String(b === button));
    const list = rows.filter(keep);
    body.replaceChildren(...(list.length ? list.map(r => row(r, items))
      : [el("tr", {}, el("td", { colspan: "6", class: "empty" }, "No cases match this filter."))]));
    shown.textContent = `Showing ${list.length} of ${rows.length} cases`;
  }
  select(buttons[chosen], FILTERS[chosen][1]);
  const head = ["Case", "Priority", "Financial impact", "Progress", "Next action", "Owner"];
  return el("section", { class: "card", id: "queue" },
    el("div", { class: "head" },
      el("div", {}, el("h2", {}, "Case queue"),
        el("p", { class: "small" }, "Ordered by kind of money, then open-order or historical amount. Severity is set from amount alone, so the two can differ. Amounts overlap and are not summed.")),
      el("div", { class: "filters", role: "group", "aria-label": "Filter cases" }, buttons)),
    el("table", {},
      el("caption", {}, "QualityCases in priority order"),
      el("thead", {}, el("tr", {}, head.map((t) => el("th", { scope: "col", class: t === "Financial impact" ? "num" : "" }, t)))),
      body),
    el("div", { class: "head" }, shown,
      el("a", { href: "#/health", class: "scope" }, "Review merchant health →")));
}
