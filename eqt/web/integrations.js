// The Integrations screen: what is connected, what came in, what was refused and why.
import { api } from "./api.js";
import { el, mark, count } from "./ui.js";
import { actor, role } from "./identity.js";
import { when, modeMark, ticketList } from "./helpdesk.js";
import { DEMO_CASE } from "./workspace.js";

const STATE = { not_configured: ["idle", "Not configured"], not_tested: ["medium", "Configured, not tested"],
  connected: ["good", "Connected"], failing: ["failed", "Last check failed"] };
const RUN = { ok: ["good", "Complete"], partial: ["medium", "Partial"], failed: ["failed", "Failed"] };
const FLOW = [["Zendesk", "Tickets changed since the last run"], ["Validate", "Required fields and shape"],
  ["Match", "Deal or order ID that EQT knows"], ["Case evidence", "Shown with its source"], ["Task", "A person drafts and approves"]];

const table = (caption, head, rows) => el("table", { class: "standards" }, el("caption", {}, caption),
  el("thead", {}, el("tr", {}, head.map(t => el("th", { scope: "col" }, t)))),
  el("tbody", {}, rows.map(r => el("tr", {}, r.map((v, i) => el("td", { "data-label": head[i] }, el("div", {}, v)))))));
const card = (title, ...nodes) => el("section", { class: "card" }, el("h2", {}, title), nodes);

function setup(s) {
  return card("Connect a Zendesk account",
    el("ol", { class: "setup" },
      el("li", {}, "Use a free Zendesk trial or sandbox for testing."),
      el("li", {}, "In Admin Center, open Apps and integrations, then APIs, then OAuth clients. Add a client of kind Confidential and copy its identifier and secret."),
      el("li", {}, "Put these in the .env file of the server, then restart it. Secrets are never entered or shown on this screen.")),
    el("pre", {}, ["EQT_ZENDESK_SUBDOMAIN=yourcompany", "EQT_ZENDESK_CLIENT_ID=…", "EQT_ZENDESK_CLIENT_SECRET=…", "EQT_ZENDESK_MODE=test"].join("\n")),
    s.missing.length ? el("p", { class: "note" }, `Missing: ${s.missing.join(", ")}`) : "",
    s.problems.map(p => el("p", { class: "note" }, p)));
}

export async function integrationsPage(refresh, message) {
  const s = await api("GET", "/api/integrations/zendesk");
  const note = el("p", { role: "status", class: "success", hidden: "hidden" });
  const error = el("p", { role: "alert", class: "error", hidden: "hidden" });
  const buttons = [];
  const action = (label, path, primary, say) => {
    const b = el("button", { type: "button", class: primary ? "btn primary" : "btn" }, label);
    buttons.push(b);
    b.onclick = async () => {
      buttons.forEach(x => x.disabled = true);
      error.hidden = true;
      note.hidden = false;
      note.textContent = `${label}: working…`;
      try {
        const { result } = await api("POST", path, { by: actor() });
        sessionStorage.setItem("eqt-sync-note", JSON.stringify(say(result)));
        refresh();
      } catch (err) {
        buttons.forEach(x => x.disabled = false);
        note.hidden = true;
        error.hidden = false;
        error.textContent = `${label} did not run: ${err.message}`;
      }
    };
    return b;
  };
  const saved = JSON.parse(sessionStorage.getItem("eqt-sync-note") || "null");
  sessionStorage.removeItem("eqt-sync-note");
  if (saved) {
    const target = saved.ok ? note : error;
    target.hidden = false;
    target.textContent = saved.text;
  }

  const head = el("div", { class: "int-head" },
    el("h1", {}, "Integrations"),
    el("p", { class: "sub" }, "Bring what customers are saying now into the case, next to the historical data."),
    el("ol", { class: "flow", "aria-label": "How a ticket becomes work" }, FLOW.map(([a, b]) => el("li", {}, el("b", {}, a), el("span", {}, b)))));

  const connection = el("section", { class: "card connection" },
    el("div", { class: "head" }, el("h2", {}, "Zendesk Support"), el("span", { class: "marks" }, modeMark(s.configured ? s.mode : ""), mark(...STATE[s.state]))),
    el("p", {}, s.configured ? `${s.subdomain}.zendesk.com · OAuth client credentials · scope ${s.scope} (read only)`
      : "Reads support tickets over the official API. Not connected."),
    s.configured && s.mode === "test" ? el("p", { class: "note" }, "Declared as a test account in the server settings. Its tickets are not real customer contacts.") : "",
    s.last_check ? el("p", { class: "small" }, `Last check ${when(s.last_check.at)} by ${s.last_check.actor}: ${s.last_check.detail}`) : "",
    s.configured && ["analyst", "manager", "admin"].includes(role()) ? el("div", { class: "actions" },
      action("Test connection", "/api/integrations/zendesk/test", false, r => ({ ok: r.ok, text: r.detail })),
      action("Sync now", "/api/integrations/zendesk/sync", true, r => ({ ok: r.status !== "failed",
        text: r.status === "failed" ? `Synchronisation failed: ${r.error}`
          : `${r.status === "partial" ? "Partly synchronised" : "Synchronised"}: ${r.fetched} read, ${r.new} new, ${r.updated} updated, ${r.unchanged} already held.`
            + (r.error ? ` ${r.error}` : r.more ? " More tickets are waiting; run it again." : "") }))) : "",
    note, error);

  if (!s.configured) return [head, message || "", connection, setup(s), limits()].filter(Boolean);

  const tile = (label, value, help) => el("div", { class: "card tile" }, el("div", { class: "label" }, label), el("strong", {}, count(value)), el("div", { class: "small" }, help));
  const unmatched = s.exceptions.filter(x => x.outcome === "unmatched").length;
  const tiles = el("div", { class: "int-tiles" },
    tile("Matched tickets", s.tickets.length, `Name a deal EQT knows${s.synthetic ? ` · ${s.synthetic} tagged synthetic` : ""}`),
    tile("Not matched", unmatched, "No known deal or order ID"),
    tile("Rejected", s.exceptions.length - unmatched, "Missing or conflicting data"),
    tile("Removed", s.removed, "Deleted in Zendesk"));

  const matched = card("Matched tickets",
    s.tickets.length ? [el("p", { class: "small" }, "Subjects have email addresses and long numbers removed. Requester names, emails and message bodies are not stored. ",
      el("a", { href: `#/case/${DEMO_CASE}` }, "See them in the demo case")), ticketList(s.tickets.slice(0, 50)),
      s.tickets.length > 50 ? el("p", { class: "small" }, `Showing 50 of ${s.tickets.length}.`) : ""]
      : el("p", { class: "empty" }, s.last_sync ? "No ticket read so far names a deal or order in the EQT data." : "Nothing imported yet. Test the connection, then sync."));
  const refused = s.exceptions.length ? card("Not used, and why",
    table("Tickets left out of every case", ["Ticket", "Outcome", "Reason"],
      s.exceptions.slice(0, 50).map(x => [`#${x.ticket_id}`, x.outcome === "unmatched" ? "Not matched" : "Rejected", x.reason]))) : "";
  const history = card("Synchronisation history",
    s.runs.length ? table("Each run, newest first", ["When", "By", "Result", "Read", "New", "Updated", "Already held", "Detail"],
      s.runs.map(r => [when(r.finished_at), r.actor, mark(...RUN[r.status]), count(r.fetched), count(r.new), count(r.updated), count(r.unchanged),
        r.error || (r.retries ? `Succeeded after ${r.retries} retr${r.retries === 1 ? "y" : "ies"}` : r.more ? "More waiting" : "—")]))
      : el("p", { class: "empty" }, "No synchronisation yet."));
  const audit = el("details", { class: "card folded" }, el("summary", {}, `Audit trail (${s.audit.length})`),
    table("Every connection action on this account", ["When", "Who", "Action", "Result", "Detail"],
      s.audit.map(a => [when(a.at), a.actor, a.action, a.ok ? "Done" : "Failed", a.detail])));
  return [head, connection, tiles, matched, refused, history, audit, limits()].filter(Boolean);
}

function limits() {
  return card("What this connection does and does not tell you",
    el("ul", { class: "plain-list" },
      el("li", {}, "It reads tickets. It never creates, edits or answers them, and never contacts a customer or merchant."),
      el("li", {}, "A ticket is linked to a deal only when it names a deal or order ID, in a configured field, the external ID, a tag, the subject or the description."),
      el("li", {}, "Comments added after the first message are not read."),
      el("li", {}, "Data is as fresh as the last run. There is no automatic schedule; Zendesk also holds back the most recent minute."),
      el("li", {}, "A ticket is a customer's report. It is not proof of a cause, a saving or an improvement.")));
}
