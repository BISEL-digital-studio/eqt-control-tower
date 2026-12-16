// What the helpdesk connection knows about one case, and the one action it supports.
import { api } from "./api.js";
import { el, mark, count } from "./ui.js";
import { actor, role } from "./identity.js";

export const when = at => at ? new Date(at).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "never";
export const STATUS_TONE = { new: "waiting", open: "waiting", pending: "progress", hold: "progress", solved: "good", closed: "idle" };
export const modeMark = mode => mode === "live" ? mark("good", "Live account") : mode === "test" ? mark("medium", "Test account")
  : mark("idle", "Not configured");

const GROUP = { held: "Still Final Sale", reported: "Reported changed", flagged: "Flagged Final Sale" };

export function ticketList(tickets) {
  return el("ul", { class: "tickets" }, tickets.map(t => el("li", {},
    el("div", { class: "t-head" },
      el("a", { href: t.url, target: "_blank", rel: "noopener noreferrer" }, `#${t.ticket_id}`),
      el("b", {}, t.subject || "No subject"), mark(STATUS_TONE[t.status] || "idle", t.status)),
    el("p", { class: "small" }, `${t.deal_ids.join(", ")} · matched by ${t.matched_by.join(", ")} · opened ${when(t.created_at)}`
      + (t.channel ? ` · via ${t.channel}` : "") + (t.mentions_refund ? " · mentions refund or Final Sale" : "")),
    t.synthetic ? el("span", { class: "tag" }, "Synthetic test ticket") : "",
    t.followup ? el("span", { class: "tag" }, `Follow-up task: ${t.followup.replaceAll("_", " ")}`) : "")));
}

export function helpdeskPanel(d, done) {
  const h = d.helpdesk;
  if (!h) return "";
  const head = el("div", { class: "head" }, el("h2", {}, "Customer tickets from the helpdesk"), modeMark(h.configured ? h.mode : ""));
  const card = (...nodes) => el("section", { class: "card helpdesk", "aria-label": "Helpdesk tickets" }, head, nodes);
  const settings = el("a", { href: "#/integrations" }, "Integrations");
  if (!h.configured) return card(el("p", {}, "No helpdesk is connected, so EQT does not know whether customers are still writing about these deals. Set it up in ", settings, "."));
  if (!h.synced_at) return card(el("p", {}, "Zendesk is configured but no synchronisation has succeeded yet. Run one in ", settings, "."),
    h.sync_error ? el("p", { class: "error", role: "alert" }, h.sync_error) : "");

  const unsolved = h.deals.reduce((n, x) => n + x.unsolved, 0);
  const error = el("p", { class: "error", role: "alert", hidden: "hidden" });
  const button = el("button", { type: "button", class: "btn primary" }, `Draft a follow-up task for ${h.to_follow_up.length} ticket${h.to_follow_up.length === 1 ? "" : "s"}`);
  button.onclick = async () => {
    button.disabled = true;
    error.hidden = true;
    try {
      await api("POST", "/api/integrations/zendesk/followup", { case_id: d.case.case_id, by: actor() });
      done();
    } catch (err) {
      button.disabled = false;
      error.hidden = false;
      error.textContent = `The task was not created: ${err.message}`;
    }
  };
  return card(
    el("p", { class: "lede" }, h.tickets.length
      ? `${count(h.tickets.length)} imported ticket${h.tickets.length === 1 ? "" : "s"} name deals in this case; ${unsolved ? "some are still unsolved." : "none is unsolved."}`
      : "No imported ticket names a deal in this case."),
    el("p", { class: "small" }, `From Zendesk ${h.subdomain}, last synchronised ${when(h.synced_at)}. `,
      h.other ? `${h.other} more name other deals of this merchant. ` : "", settings),
    h.sync_error ? el("p", { class: "note" }, `The latest synchronisation had a problem, so this may be out of date: ${h.sync_error}`) : "",
    h.deals.length ? el("ul", { class: "deal-tickets" }, h.deals.map(x => el("li", { class: x.group },
      el("b", {}, x.deal_id), el("span", { class: "tag" }, GROUP[x.group]),
      el("span", {}, `${x.tickets} ticket${x.tickets === 1 ? "" : "s"}, ${x.unsolved} unsolved`)))) : "",
    h.tickets.length ? el("details", {}, el("summary", {}, "Read the tickets"), ticketList(h.tickets)) : "",
    el("p", { class: "note" }, "A ticket shows that a customer wrote and which deal it names. It does not show that the Final Sale flag caused the problem, or that the deal is still wrong. No ticket is not proof that customers are unaffected."),
    h.to_follow_up.length && role() === "analyst" ? el("div", {}, button,
      el("p", { class: "small" }, `Creates a draft in Action plans, recorded as ${actor()}. It still has to be submitted and approved. Nothing is sent to Zendesk or to customers.`), error)
      : h.tickets.some(t => t.followup) ? el("p", { class: "success" }, "Every unsolved ticket has a follow-up task. See ", el("a", { href: "#/workspace" }, "My workspace"), ".") : "");
}
