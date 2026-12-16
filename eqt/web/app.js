import { el, money, count, percent, mark, figure } from "./ui.js";
import { queue } from "./queue.js";
import { api } from "./api.js";
import { banner } from "./banner.js";
import { healthPage } from "./health.js";
import { operationsPage } from "./operations.js";
import { integrationsPage } from "./integrations.js";
import { casePage } from "./case.js";
import { workspacePage, workload } from "./workspace.js";

const main = document.getElementById("main");

function top(d) {
  const e = d.exposure, h = d.headline;
  const tile = (cls, href, label, value, note) => el("a", { class: `card tile ${cls}`, href },
    el("div", { class: "label" }, label), el("strong", {}, value), el("div", { class: "small" }, note));
  const platform = `#/case/${e.case_id}`;
  const waiting = tile("", "#queue", "Cases awaiting approval", count(h.awaiting), "No action leaves without a person");
  waiting.addEventListener("click", () => document.querySelectorAll(".filters button")[1].click());
  return el("section", { class: "top", id: "overview" },
    el("h1", {}, `${h.breached} of ${h.standards} standards are breached. ${h.awaiting} cases are waiting for approval.`),
    el("p", { class: "sub" }, "Standards are measured on the source data, before any correction."),
    el("div", { class: "kpis" },
      tile("lead", "#standards", "Standards breached", `${h.breached} of ${h.standards}`, "Platform, source data"),
      waiting,
      el("div", { class: "card exposure" },
        el("a", { class: "pair", href: platform },
          figure("Estimated historical exposure associated with Final Sale misconfiguration",
            e.historical, money, `${count(e.affected_orders)} affected orders in the sample`),
          figure("Exposure on open orders", e.open, money,
            e.open_orders.value === null ? "" : `${count(e.open_orders.value)} orders not yet redeemed or refunded`)),
        el("p", { class: "small" }, "Two separate measures of one problem. Do not add them. Neither is a guaranteed saving. ",
          el("a", { href: platform }, "Open the platform case")))));
}

function coverage(c) {
  const known = c.signals.value !== null && c.cases.value !== null;
  const meter = (t) => {
    const share = t.signals ? (100 * t.cases) / t.signals : 0;
    return el("li", {},
      el("span", {}, t.label), el("b", {}, `${t.cases} of ${t.signals ?? "withheld"}`),
      el("span", { class: "track", "aria-hidden": "true" }, el("i", { style: `width:${share}%` })));
  };
  return el("section", { class: "card coverage", "aria-label": "Coverage" },
    el("h2", {}, "Coverage"),
    el("p", { class: "lede" }, known
      ? `${c.cases.value} of ${c.signals.value} detected signals became QualityCases.`
      : "Coverage is withheld: the counts could not be reproduced."),
    el("ul", {}, c.by_type.map(meter)),
    el("p", { class: "small" }, "A run opens the platform signals and the two largest of each type. The rest are detected and not managed."));
}

function standards(list) {
  const value = (s) => s.value === null ? "withheld" : s.limit < 1 && s.limit > 0 ? percent(s.value) : count(s.value);
  const limit = (s) => s.limit < 1 && s.limit > 0 ? percent(s.limit) : count(s.limit);
  return el("section", { class: "card", id: "standards" },
    el("div", { class: "head" }, el("h2", {}, "Standards"), el("span", { class: "small" }, "Platform, source data")),
    el("table", { class: "standards" },
      el("caption", {}, "Each standard, its measured value and its limit"),
      el("thead", {}, el("tr", {}, ["Standard", "Measured", "Limit", "State", "Owner"].map((t, i) =>
        el("th", { scope: "col", class: i === 1 || i === 2 ? "num" : "" }, t)))),
      el("tbody", {}, list.map((s) => el("tr", {},
        el("td", { "data-label": "Standard" }, el("div", {}, el("span", { class: "scope" }, s.name), el("div", { class: "small" }, s.id))),
        el("td", { "data-label": "Measured", class: "num", title: s.withheld || s.source }, `${value(s)} ${s.unit}`),
        el("td", { "data-label": "Limit", class: "num" }, limit(s)),
        el("td", { "data-label": "State" }, s.breached ? mark("failed", "Breached") : mark("good", "Met")),
        el("td", { "data-label": "Owner" }, s.owner))))));
}

function checks(d) {
  const v = d.verification, c = d.cost;
  const tally = (rows) => el("dl", { class: "tally" }, rows.flatMap(([k, n]) => [el("dt", {}, k), el("dd", {}, n)]));
  return el("div", { class: "checks", id: "checks" },
    coverage(d.coverage),
    el("section", { class: "card" },
      el("h2", {}, "Configuration verification"),
      tally([["Not run", v.not_run], ["Failed", v.failed], ["Passed", v.passed]]),
      el("p", { class: "small" }, "Checks the catalog view after a merchant-confirmed correction."),
      el("h3", {}, "Customer-outcome verification"),
      tally([["Pending", v.outcome_pending], ...(v.measured ? [["Measured", v.measured]] : [])]),
      el("p", { class: "small" }, v.measured
        ? "Measured results use synthetic follow-up orders. They show the method, not an operational improvement."
        : "No orders exist after any correction, so no change in refunds or contacts has been measured.")),
    el("section", { class: "card" },
      el("h2", {}, "Model cost of this run"),
      el("p", { class: "cost" }, c.list_usd.value === null ? "withheld" : `$${c.list_usd.value.toFixed(4)}`),
      el("p", { class: "label" }, "List price of the paid calls"),
      tally([["Paid calls", c.paid_calls], ["Served from cache", c.cached_calls]]),
      el("p", { class: "small" }, "Cached outputs are not re-costed, so this is below the cost of an uncached run, which has not been measured for this pipeline.")));
}

function demonstrated(d) {
  return el("section", { class: "demo", id: "scope" },
    el("p", {}, `Shown in this recorded run: the model chose the specialists for ${d.run.chosen_by_model.value ?? "withheld"} of ${d.run.handled.value ?? "withheld"} signals, and a simulated merchant reply triggered further agents with no human step in between.`),
    el("p", {}, `Outside this recorded run: automatic alerting, a live message transport or write access to any production system. ${d.mode === "walkthrough" ? "Your walkthrough writes only to a local copy." : "This screen shows the recorded run."}`));
}

async function overview(refresh, message) {
  const [d, team] = await Promise.all([api("GET", "/api/overview"), api("GET", "/api/team")]);
  return [banner(d.mode, refresh), message ? el("p", { class: "success", role: "status" }, message) : "",
    el("p", { class: "sub" }, "Company overview: the same for everyone. Your own tasks are in ",
      el("a", { href: "#/workspace" }, "My workspace"), "."),
    top(d), workload(team), checks(d), queue(d.queue, team.items), standards(d.standards), demonstrated(d)].filter(Boolean);
}

let shown = "", latest = 0;

// Case files and merchant health are separate views within the tower.
async function render(message, force) {
  if (location.hash === "#main") return;
  const match = location.hash.match(/^#\/case\/(.+)$/);
  const health = location.hash.match(/^#\/health(?:\/([^/]+))?$/);
  const ops = location.hash.match(/^#\/operations(?:\/(health|walkthrough|recorded|merchant)\/([\w-]+))?$/);
  const home = !location.hash || location.hash === "#/workspace"; // where each person lands
  const links = location.hash === "#/integrations";
  const view = links ? "integrations" : ops || health ? location.hash : match ? match[1] : home ? "workspace" : "overview";
  const anchor = () => !match && document.getElementById(location.hash.slice(1))?.scrollIntoView();
  if (view === shown && !force) return;
  const turn = ++latest, keep = view === shown ? scrollY : 0;
  main.setAttribute("aria-busy", "true");
  if (view !== shown) main.replaceChildren(el("p", { class: "loading" }, "Loading…"));
  const refresh = (text) => render(text, true);
  try {
    const nodes = await (links ? integrationsPage(refresh) : ops ? operationsPage(ops[1], ops[2], refresh, message) : health ? healthPage(health[1]) : match ? casePage(view, refresh, message) : home ? workspacePage(refresh, message) : overview(refresh, message));
    if (turn !== latest) return;
    main.replaceChildren(...nodes.filter(Boolean));
    if (links) {
      document.getElementById("mode-chip").textContent = "Read-only connection";
      document.getElementById("mode-note").textContent = "Nothing is written to the helpdesk.";
    } else if (ops) {
      document.getElementById("mode-chip").textContent = "Local simulation";
      document.getElementById("mode-note").textContent = "No messages leave this device.";
    } else if (health) {
      document.getElementById("mode-chip").textContent = "Local review";
      document.getElementById("mode-note").textContent = "Source snapshot. Health cases stay on this device.";
    }
    shown = view;
    scrollTo({ top: keep, behavior: "instant" });
    if (!keep) anchor();
  } catch (err) {
    if (turn !== latest) return;
    shown = "";
    const retry = el("button", { type: "button", class: "btn" }, "Try again");
    retry.addEventListener("click", () => render("", true));
    main.replaceChildren(el("p", { class: "error", role: "alert" }, `This screen could not be loaded: ${err.message}.`),
      el("p", {}, retry, " ", el("a", { href: "#overview" }, "Back to the Control Tower")));
  }
  main.setAttribute("aria-busy", "false");
  dispatchEvent(new Event("viewchange"));
}

addEventListener("hashchange", () => render());
addEventListener("identitychange", () => render("", true));
render();
