import { plansPanel } from "./plans.js";
import { api } from "./api.js";
import { el, mark, percent, count } from "./ui.js";
import { block, facts } from "./sections.js";

const state = { query: "", filter: "All", page: 0 };
const colors = { Healthy: "good", Watchlist: "medium", "At Risk": "high", Critical: "critical" };
const labels = { refunds: "Refunded", contacts: "With contact", escalations: "Escalated" };
const badge = band => mark(colors[band] || "idle", band);
const small = text => el("p", { class: "small" }, text);
const signed = n => n == null ? "—" : (n > 0 ? "+" : "") + n;
const link = (href, text) => el("a", { href, class: "scope" }, text);
const button = (text, click, primary = false) => {
  const b = el("button", { type: "button", class: primary ? "btn primary" : "btn" }, text);
  b.onclick = click;
  return b;
};

function table(headers, rows) {
  return el("table", {}, el("thead", {}, el("tr", {}, headers.map(h => el("th", { scope: "col" }, h)))),
    el("tbody", {}, rows.map(row => el("tr", {}, row.map((cell, i) =>
      el("td", { "data-label": headers[i] }, cell))))));
}

function method(data) {
  const { start, split, end } = data.periods;
  return el("details", {}, el("summary", {}, "How health and change are assessed"),
    el("p", {}, `Orders from ${start} to before ${split} versus ${split} through ${end}. Each order counts once per signal using all linked outcomes in the snapshot. Newer orders may have less follow-up.`),
    el("p", {}, `Start at 100. Subtract points in proportion to each order rate up to these caps. At least ${data.minimum} orders per scored period.`),
    facts(Object.entries(data.weights).map(([k, [weight, cap]]) => [labels[k], `${weight} points at ${percent(cap)} incidence`])),
    el("p", {}, data.bands.map(([floor, band]) => `${band} ≥ ${floor}`).join(" · ")),
    small(`Change requires ${data.change} score points and a contributing rate moving at least ${data.rate_change} percentage points. These are review rules, not statistical tests. No live monitoring.`));
}

function list(data) {
  const search = el("input", { type: "text", placeholder: "Merchant name or ID", "aria-label": "Find merchant" });
  search.value = state.query;
  const results = el("div", {});
  const filters = el("div", { class: "filters" });
  const criteria = { All: () => true, Eligible: r => r.eligible, Deterioration: r => r.change === "Deterioration",
    "Open cases": r => r.opened };
  for (const label of [...Object.keys(colors), "Insufficient data"]) criteria[label] = r => r.band === label;
  const size = 15;
  function show() {
    const term = state.query.trim().toLowerCase();
    const rows = data.rows.filter(r => criteria[state.filter](r) && (r.name + " " + r.id).toLowerCase().includes(term));
    state.page = Math.min(state.page, Math.max(0, Math.ceil(rows.length / size) - 1));
    const start = size * state.page;
    for (const b of filters.children) b.setAttribute("aria-pressed", String(b.dataset.label === state.filter));
    if (!rows.length) {
      results.replaceChildren(el("p", { role: "status" }, "No matching merchants. Clear the search or choose another filter."));
      return;
    }
    function turn(by) {
      state.page += by;
      show();
      search.scrollIntoView();
    }
    const prev = button("Previous", () => turn(-1)), next = button("Next", () => turn(1));
    prev.disabled = !start;
    next.disabled = start + size >= rows.length;
    results.replaceChildren(el("div", { class: "head" },
      el("p", { role: "status" }, `${start + 1}–${Math.min(start + size, rows.length)} of ${count(rows.length)} merchants`),
      el("div", { class: "actions" }, prev, next)),
      table(["Merchant", "Orders", "Health", "Score", "Change", "Review"], rows.slice(start, start + size).map(r => [
        el("div", {}, link(`#/health/${r.id}`, r.name), small(r.id + " · " + r.status)),
        r.orders, badge(r.band), r.score ?? "—", el("div", {}, signed(r.delta), small(r.change)),
        r.opened ? "Open case" : r.eligible ? "Eligible" : "—",
      ])));
  }
  for (const [label, test] of Object.entries(criteria)) {
    const b = button(`${label} (${count(data.rows.filter(test).length)})`, () => {
      state.filter = label;
      state.page = 0;
      show();
    });
    b.className = "";
    b.dataset.label = label;
    filters.append(b);
  }
  search.oninput = () => { state.query = search.value; state.page = 0; show(); };
  show();
  return [el("div", {}, link("#queue", "← Case queue"), el("h1", {}, "Merchant health"),
    el("p", { class: "sub" }, `Order cohort ${data.periods.split} to ${data.periods.end} · Active merchants below ${data.review} qualify for local review. Eligible merchants appear first, lowest score first.`)),
    el("section", { class: "card column" }, filters, search, results, method(data))];
}

function review(data, initial, plans) {
  const panel = el("section", { class: "card column" });
  function render(d) {
    const m = d.merchant, current = d.cases.at(-1);
    const status = el("p", { role: "status", class: "small" });
    panel.replaceChildren(el("h2", {}, current ? current.case_id : "QualityCase review"),
      el("p", {}, m.eligible ? `Active merchant below ${data.review}. Investigate the order evidence before deciding on any intervention.` :
        `No new review trigger. Requires active status and a score below ${data.review}.`),
      small("Local investigation only. Opening a case authorises no messages or configuration changes."));
    if (current) {
      plans.replaceChildren(plansPanel("health", current.case_id));
      panel.append(mark("progress", "Open"), el("p", {}, current.title),
        button("View action plans", () => plans.scrollIntoView()),
        small(`${current.standard_id} · ${current.severity} priority · ${current.exposure.note}`),
        el("details", {}, el("summary", {}, "Saved evidence and history"),
          ...d.cases.map(c => el("pre", {}, JSON.stringify(c, null, 2)))));
    }
    if (d.can_update) {
      const save = button(current ? "Update case evidence" : "Open local QualityCase", async () => {
        save.disabled = true;
        status.textContent = "Saving…";
        try {
          render(await api("POST", `/api/health/${m.merchant_id}/case`, {}));
        } catch (error) {
          status.textContent = error.message;
          save.disabled = false;
        }
      }, true);
      panel.append(save, status);
    }
    for (const id of d.related) panel.append(link(`#/case/${id}`, "Related case · " + id));
  }
  render(initial);
  return panel;
}

function detail(data, d) {
  const plans = el("div", {});
  const m = d.merchant, now = m.current, prior = m.previous;
  const metric = x => x.rate == null ? "—" : `${x.count} · ${percent(x.rate)}`;
  const formatScore = x => x.score == null ? "Insufficient data" : x.score + " / 100";
  return [el("div", {}, link("#/health", "← Merchant health"), el("h1", {}, m.merchant_name),
    el("p", { class: "sub" }, `${m.merchant_id} · ${m.status} · Source snapshot through ${data.periods.end}`)),
    el("div", { class: "grid two" },
      block("Health assessment", el("div", { class: "marks" }, badge(now.band), mark("idle", formatScore(now))),
        facts([["Score change", signed(m.delta) + " · " + m.change],
          ["Change drivers", m.change_drivers.join(", ") || "—"],
          ["Response time", m.avg_response_days == null ? "Unknown" : m.avg_response_days + " days"],
          ["Final Sale errors", m.deals ? m.flagged + " of " + m.deals + " deals" : "No catalog rows"]]),
        small("Response time and catalog flags are snapshot context and carry no points.")),
      review(data, d, plans)),
    block("Order evidence", el("p", {}, now.score == null ? `Fewer than ${data.minimum} recent orders. No classification assigned.` :
      `Deductions from 100, largest first: ${m.drivers.join(", ") || "none"}.`),
      small(`Prior cohort from ${data.periods.start} · Recent cohort from ${data.periods.split} through ${data.periods.end}. Changes in percentage points.`),
      table(["Signal", `Prior · ${prior.orders} orders`, `Recent · ${now.orders} orders`, "Change", "Points deducted"],
        Object.keys(labels).map(k => [labels[k], metric(prior.metrics[k]), metric(now.metrics[k]),
          signed(m.rates[k]), now.metrics[k].points ?? "—"])),
      facts([["Prior score", formatScore(prior)], ["Recent score", formatScore(now)]]),
      el("details", {}, el("summary", {}, "Orders with one or more signals"),
        el("pre", {}, "Prior cohort\n" + (prior.affected_ids.join(", ") || "None") +
          "\n\nRecent cohort\n" + (now.affected_ids.join(", ") || "None"))), method(data)), plans];
}

export async function healthPage(mid) {
  const data = await api("GET", "/api/health");
  return mid ? detail(data, await api("GET", "/api/health/" + encodeURIComponent(mid))) : list(data);
}
