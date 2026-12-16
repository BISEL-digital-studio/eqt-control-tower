// Investigation, communication hub and verification.
import { el, money, count, percent, mark } from "./ui.js";
import { CONFIG, cap } from "./queue.js";

export const block = (title, ...nodes) => el("section", { class: "card" }, el("h2", {}, title), nodes);
export const facts = (rows) => el("dl", { class: "facts" }, rows.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));
export const chips = (ids) => el("ul", { class: "chips" }, ids.map((i) => el("li", {}, i)));
const more = (title, ...nodes) => el("details", {}, el("summary", {}, title), nodes);
const code = (text) => el("pre", {}, text);
const VERDICT = { supported: "good", refuted: "failed", inconclusive: "medium" };

function hypotheses(list) {
  if (!list.length) return el("p", { class: "empty" }, "No root-cause hypotheses apply to this kind of case.");
  const n = (v) => list.filter((h) => h.verdict === v).length;
  return el("div", {},
    el("p", { class: "small" }, `${n("supported")} supported, ${n("refuted")} refuted, ${n("inconclusive")} inconclusive. Tested across the platform, with each rule fixed before the result.`),
    el("ul", { class: "rows" }, list.map((h) => el("li", {},
      mark(VERDICT[h.verdict], cap(h.verdict)), el("b", {}, h.statement), el("p", { class: "small" }, h.rule),
      more("Query and result", el("p", { class: "small" }, h.query_name), code(h.sql), code(JSON.stringify(h.observed, null, 1)))))));
}

function row(head, values) {
  return el("tr", {}, values.map((v, i) => el("td", { "data-label": head[i] }, el("div", {}, v))));
}

function comparison(o) {
  const head = ["Orders", "Count", "Refund per order", "Contacts per order"];
  const groups = [["misconfigured", "Misconfigured"], ["clean", "Correctly set"]];
  return el("table", { class: "plain" }, el("caption", {}, "Orders with and without a misconfigured policy"),
    el("thead", {}, el("tr", {}, head.map((t) => el("th", { scope: "col" }, t)))),
    el("tbody", {}, groups.map(([k, label]) => row(head, [label, count(o.orders[k]),
      `$${o.refund_per_order[k].toFixed(2)}`, o.contacts_per_order[k].toFixed(3)]))));
}

function impact(d) {
  const i = d.case.impact, f = d.figures;
  const source = facts([["Historical figure", `${f.historical.formula}. ${f.historical.source}`],
    ...(f.open ? [["Open-order figure", `${f.open.formula}. ${f.open.source}`]] : [])]);
  if (!i?.observed.orders) return el("div", {}, source);
  const o = i.observed;
  return el("div", {}, source,
    el("h3", {}, "Platform-wide comparison, not this case alone"),
    comparison(o),
    el("p", { class: "small" }, i.caveat), more("Query", code(i.sql)));
}

export function investigation(d) {
  const c = d.case, b = c.breach, e = c.evidence, s = d.signal, r = d.routing;
  const measure = b.limit > 0 && b.limit < 1 ? percent : count;
  const formatMetric = e.metric.endsWith("_rate") ? percent : e.metric.endsWith("_usd") ? money : count;
  const evidenceCount = (label, total, ids) => [
    e.truncated && total == null ? label + " listed" : label, count(total ?? ids.length),
  ];
  return el("div", { class: "grid two" },
    block("Signal and standard", facts([
      ["Original signal", s.title], ["Detector", s.type], ["Standard", `${d.standard.name} (${d.standard.id})`],
      ["Measured", `${measure(b.value)}, limit ${measure(b.limit)}`], ["Standard owner", d.standard.owner],
      ["Specialists chosen by", r.decided_by === "orchestrator" ? "the model (orchestrator)" : r.decided_by],
      ["Ran", r.results.map((x) => `${x.specialist} (${x.status})`).join(", ") || "none"]]),
      el("p", { class: "small" }, r.rationale)),
    block("Evidence", facts([["Metric", `${e.metric}: ${formatMetric(e.value)}`],
      evidenceCount("Merchants", e.row_counts.merchants, e.merchant_ids),
      evidenceCount("Deals", e.row_counts.deals ?? e.row_counts.deals_in_catalog, e.deal_ids),
      ["Orders listed", count(e.order_ids?.length ?? 0)]]),
      e.deal_ids?.length ? more(`Deal IDs (${count(Math.min(e.deal_ids.length, 100))} shown)`, chips(e.deal_ids.slice(0, 100))) : "",
      e.order_ids?.length ? more(`Order IDs (${count(Math.min(e.order_ids.length, 100))} shown)`, chips(e.order_ids.slice(0, 100))) : "",
      more("Standard query", code(b.sql)),
      el("p", { class: "small" }, "Source: cases.json and signals.json of the recorded run, checked against the dataset.")),
    block("Root-cause hypotheses", hypotheses(c.hypotheses)),
    block("Financial impact", impact(d)));
}

const letter = (m, label) => el("article", { class: "letter" },
  el("p", { class: "small" }, `${label} · ${m.file} · LocalOutbox, not delivered`),
  el("b", {}, m.subject), el("p", { class: "small" }, `To: ${m.to}`), el("pre", { class: "body" }, m.body));

function replyPanel(d) {
  const r = d.reply;
  if (!r) return el("p", { class: "empty" }, "No merchant reply is seeded for this case.");
  if (r.loaded) return el("article", { class: "letter inbound" },
    el("p", { class: "tag" }, "Simulated reply, seeded text written for this demo"), el("pre", { class: "body" }, r.text));
  return el("p", { class: "empty" }, d.case.status === "rejected"
    ? "Nothing was sent, so there is no reply to read." : "No reply yet.");
}

function extraction(r) {
  if (!r?.loaded) return el("p", { class: "empty" }, "Nothing has been extracted yet.");
  const x = r.reading;
  return el("div", {}, facts([["Intent", x.intent.replaceAll("_", " ")], ["Confirmed by the model", x.confirmed_deal_ids.join(", ")],
    ["Declined or postponed", x.declined_deal_ids.join(", ") || "none"], ["Reason given", x.declined_reason || "none"],
    ["Commitment", x.commitment_summary], ["Tone note", x.tone_note], ["Counted after the code check", `${r.counted.length} deals`]]),
    el("p", { class: "small" }, "A deal counts only if it was approved and the reply names it. Output replayed from the cache of the live run."));
}

export function communication(d) {
  const [first, ...rest] = d.emails;
  return el("div", { class: "grid two" },
    block("Communication",
      first ? letter(first, "First email") : el("p", { class: "empty" }, "Nothing has been sent."),
      replyPanel(d),
      rest.map((m) => letter(m, "Second email"))),
    el("div", { class: "column" },
      block("What ReplyReader extracted", extraction(d.reply)),
      block("Merchant memory", d.memory.length ? d.memory.map((s) => el("div", {}, el("h3", {}, s.section),
        s.entries.length ? el("ul", { class: "history" }, s.entries.map((x) => el("li", {}, x))) : el("p", { class: "empty" }, "Nothing yet.")))
        : el("p", { class: "empty" }, "Nothing has been written yet. It is written when the first email is sent."))));
}

function dealTable(d) {
  const read = d.confirmed.length > 0 || d.case.verification.configuration !== "not_run";
  const state = (x) => x.confirmed ? mark("good", "Confirmed by merchant")
    : read ? mark("failed", "Still Final Sale") : mark("idle", "Not changed");
  const head = ["Deal", "Category", "Policy now", "Orders", "Refunded", "Contacts", "State"];
  return el("table", { class: "plain" }, el("caption", {}, "Affected deals and their current state"),
    el("thead", {}, el("tr", {}, head.map((t) => el("th", { scope: "col" }, t)))),
    el("tbody", {}, d.deals.map((x) => row(head, [x.deal_id, x.category,
      x.confirmed ? d.case.action.new_policy : x.sale_policy, count(x.orders), money(x.refunded_usd),
      count(x.contacts), state(x)]))));
}

export function verification(d) {
  const v = d.case.verification;
  return el("div", { class: "column" },
    d.deals.length ? block("Deals",
      el("p", { class: "lede" }, d.confirmed.length ? `${d.confirmed.length} confirmed, ${d.remaining.length} still open.` : `${d.deals.length} affected, none corrected yet.`),
      dealTable(d),
      el("p", { class: "small" }, "Orders, refunds and contacts are past figures per deal. Policy changes apply to a copy of the catalog in memory. The dataset is not modified.")) : "",
    el("div", { class: "grid three" },
      block("Configuration verification", mark(...CONFIG[v.configuration]),
        el("p", { class: "small" }, v.basis || "Runs after a merchant-confirmed correction.")),
      block("Customer-outcome verification", d.journey.measured
        ? [d.journey.measured.verdict === "pending" ? mark("medium", "Pending") : mark("good", "Measured"), el("p", { class: "small" }, `${d.journey.measured.label}${d.journey.measured.synthetic ? ", on synthetic data" : ""}. See the measured result.`)]
        : [mark("idle", cap(v.customer_outcome)), el("p", { class: "small" }, v.customer_outcome_note)]),
      block("Outstanding", el("ul", { class: "history" }, d.outstanding.map((x) => el("li", {}, x))))));
}
