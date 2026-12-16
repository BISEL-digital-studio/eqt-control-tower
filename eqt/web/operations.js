import { api } from "./api.js";
import { el, mark } from "./ui.js";
import { actor, role, signature, who } from "./identity.js";

const url = "/api/operations";
const route = t => "#/operations/" + t.source + "/" + t.case_id;
const link = (href, label) => el("a", { href }, label);
const small = s => el("p", { class: "small" }, s);
const group = (...items) => el("div", { class: "actions" }, ...items);
const details = (label, ...items) => el("details", {}, el("summary", {}, label), ...items);
const time = s => new Date(s).toLocaleString();
const raw = x => el("pre", {}, JSON.stringify(x, null, 2));
function button(label, fn, primary = false) {
  const b = el("button", { type: "button", class: primary ? "btn primary" : "btn" }, label);
  b.onclick = fn;
  return b;
}

function field(name, label, value = "", choices, type = "text") {
  const node = choices ? el("select", {}, choices.map(([k, v]) => el("option", { value: k }, v)))
    : type === "textarea" ? el("textarea", { rows: "5", maxlength: name === "body" ? 12000 : 1500 })
    : el("input", { type, maxlength: "120" });
  node.name = name;
  node.required = true;
  if (value) node.value = value;
  return el("label", { class: "label" }, label, node);
}

// Which simulated role sees each action. Anything not listed is the analyst's work.
const OWNER = { approve: "manager", reject: "manager", review: "manager", verify: "reviewer" };
const allowed = action => (OWNER[action] || "analyst") === role() || (action === "deliver" && role() === "operator");
const commands = {
  draft: "Prepare draft", edit: "Edit message", submit: "Request approval", approve: "Approve",
  reject: "Reject", dispatch: "Simulate dispatch", receive: "Register reply", process: "Run ReplyReader", acknowledge: "Record reply review",
  confirm: "Confirm promise", dismiss: "Dismiss", link: "Link task", dispute: "Record dispute",
  withdraw: "Record withdrawal", deliver: "Submit fulfilment evidence", verify: "Verify fulfilment",
  reopen: "Reopen", schedule: "Schedule follow-up", complete: "Complete follow-up",
  escalate: "Request escalation", review: "Review escalation",
};
const transitions = {
  draft: ["submit", "edit"], "pending approval": ["approve", "reject", "edit"],
  approved: ["dispatch", "edit"], rejected: ["edit"], "simulated sent": ["receive", "schedule"],
  received: ["process", "schedule"], processed: ["acknowledge", "schedule"], reviewed: ["schedule"], pending: ["confirm", "dismiss", "schedule"],
  confirmed: ["link", "deliver", "schedule", "dispute", "withdraw"],
  delivered: ["verify", "link", "reopen", "dispute", "withdraw", "schedule"],
  verified: ["reopen"], disputed: ["reopen", "withdraw", "schedule"],
  scheduled: ["complete"], "pending review": ["review"],
};

function openForm(box, t, action, row, refresh) {
  const extra = [];
  if (action === "draft") {
    const kinds = ["initial", "clarification", "follow-up", "reminder", "missed", "evidence"];
    extra.push(field("kind", "Request type", "", kinds.map(k => [k, k])),
      field("plan_id", "Related plan", "", [["none", "Case only"], ...t.plans.map(p => [p.id, p.objective])]));
  }
  if (action === "receive" || action === "edit") {
    extra.push(field("subject", "Subject", action === "edit" ? row.subject : ""),
      field("body", action === "edit" ? "Message" : "Original simulated reply",
        action === "edit" ? row.body : "", null, "textarea"));
  }
  if (action === "link") {
    const tasks = t.plans.flatMap(p => p.tasks.filter(x => x.status !== "cancelled")
      .map(x => [p.id + "/" + x.id, p.objective + " · " + x.title + " · " + x.status]));
    extra.push(tasks.length ? field("task", "Plan and task", "", tasks) :
      small("Open Action plans and create a task for this case first."));
  }
  if (action === "schedule") extra.push(field("owner", "Internal owner"),
    field("reminder", "Internal reminder date · UTC", "", null, "date"));
  const prompt = { acknowledge: "Interpretation, uncertainty and next step", deliver: "Fulfilment evidence or record reference", verify: "Independent check and evidence",
    complete: "Completion notes", review: "Review decision and next step" }[action] || "Reason";
  const error = el("p", { role: "alert", class: "problem" });
  const save = el("button", { type: "submit", class: "btn primary" }, "Save locally");
  const form = el("form", { class: "column" }, el("h3", {}, commands[action]),
    small(t.merchant + " · " + t.role + " · Use demo names and synthetic data only."),
    row ? el("p", {}, row.subject || row.quote || row.reason) : "",
    row?.body ? el("pre", {}, row.body) : "", row?.evidence ? small("Submitted evidence · " + row.evidence) : "",
    ...extra, signature(), field("reason", prompt, "", null, "textarea"),
    error, group(save, button("Dismiss form", () => box.replaceChildren())));
  let key = crypto.randomUUID();
  form.oninput = () => { key = crypto.randomUUID(); };
  form.onsubmit = async e => {
    e.preventDefault();
    if (save.disabled) return;
    const values = Object.fromEntries(new FormData(form));
    if (values.plan_id === "none") delete values.plan_id;
    if (values.task) {
      [values.plan_id, values.task_id] = values.task.split("/");
      delete values.task;
    }
    save.disabled = true;
    try {
      await api("POST", url, { ...values, actor: actor(), action, target: row?.id, source: t.source,
        case_id: t.case_id, version: t.version, revision: t.revision, request_id: key });
      refresh(commands[action] + " · saved locally");
    } catch (e) {
      error.textContent = e.message;
      save.disabled = false;
    }
  };
  box.replaceChildren(form);
  box.scrollIntoView();
}

function entry(t, row, section, act) {
  // Held on the case page. Shown here so there is one conversation, and read-only.
  if (row.from_case) {
    return el("article", { class: "entry" }, el("div", { class: "marks" }, mark("idle", "From the case"),
      mark("progress", row.status)), small(row.direction), el("h3", {}, row.subject),
      details("Read message", el("p", { style: "white-space:pre-line" }, row.body)));
  }
  const flags = t.flags[row.id] || [];
  const plan = t.plans.find(p => p.id === row.plan_id);
  const task = plan?.tasks.find(x => x.id === row.task_id);
  const source = t.messages.find(m => m.id === (row.message_id || row.reply_to));
  const related = t.commitments.find(p => p.id === row.target);
  const actions = [...(transitions[row.status] || [])];
  if (flags.some(f => !["Due soon", "Upcoming", "Due today"].includes(f)) &&
      !t.escalations.some(e => e.target === row.id && e.status === "pending review")) actions.push("escalate");
  const items = [];
  if (row.body) {
    items.push(small(row.direction + " · " + time(row.at) + " · Message revision " + row.revision),
      el("h3", {}, row.subject), el("p", {}, row.body));
    if (row.approval) items.push(small(row.approval.decision + " by " + row.approval.actor +
      " · " + row.approval.reason + " · revision " + row.approval.revision));
    if (row.reading.length) items.push(el("h3", {}, row.review ? "ReplyReader · reviewed by " + row.review.actor : "ReplyReader · review required"),
      ...row.reading.map(r => el("blockquote", {}, r.quote, small(r.tags.join(" · ") +
        (r.candidate ? " · Proposed promise · " + (r.due || "No explicit date") : " · Check manually")))));
    if (row.review) items.push(small(row.review.reason));
    const promises = t.commitments.filter(p => p.message_id === row.id);
    if (promises.length) items.push(details("Linked promises", promises.map(p => small(p.status + " · " + p.quote))));
  } else if (row.quote) {
    items.push(el("blockquote", {}, row.quote), small("Merchant · " + (row.due ? "Promised by " + row.due : "No explicit deadline")),
      row.evidence ? el("p", {}, "Evidence · " + row.evidence) : "",
      row.verification ? small("Verified by " + row.verification.actor + " · " + row.verification.reason) : "");
  } else if (row.triggers) {
    items.push(el("h3", {}, row.triggers.join(" · ")), small(time(row.at) + " · Previously " + row.previous),
      el("p", {}, row.reason), small(row.review?.reason || "Review the case and plan, clarify timing or schedule a follow-up."));
  } else {
    items.push(el("h3", {}, "Internal reminder · " + row.due), small(row.owner),
      el("p", {}, row.reason), row.completion ? small(row.completion.reason) : "");
  }
  return el("article", { class: "entry" }, el("div", { class: "marks" }, mark("idle", section),
    mark(row.status === "verified" ? "good" : "progress", row.status), flags.map(f => mark("high", f))),
    ...items, plan ? small(plan.objective + (task ? " · " + task.title + " · " + task.status : "")) : "",
    related ? small("Linked promise · " + related.quote) : "",
    source ? details("Original message · " + source.subject, el("p", {}, source.body)) : "",
    t.current ? group(actions.filter(allowed).map((a, i) => button(commands[a], () => act(a, row), i === 0))) : "");
}

export async function operationsPage(source, caseId, refresh, note) {
  const merchant = source === "merchant" ? caseId : null;
  if (merchant) source = null;
  const threads = await api("GET", url + (source ? "?" + new URLSearchParams({ source, case_id: caseId }) : ""));
  const results = el("div", { class: "column" });
  const box = el("div", { class: "form-area" });
  const records = threads.flatMap(t => Object.entries({ Inbox: t.messages, Commitments: t.commitments,
    "Follow-ups": t.reminders, Escalations: t.escalations,
    "From the case": t.case_messages.map(m => ({ ...m, from_case: true })) }).flatMap(([section, rows]) =>
    [...rows].reverse().map(row => ({ t, section, row, flags: t.flags[row.id] || [] }))));
  const options = values => [["all", "All"], ...Array.from(new Set(values)).map(x => [x, x])];
  const filters = el("div", { class: "filters-bar" },
    field("search", "Merchant or case"), field("section", "Queue", "", options(["From the case", "Inbox", "Commitments", "Follow-ups", "Escalations"])),
    field("status", "Status", "", options(records.map(x => x.row.status))));
  const [search, queue, status] = filters.querySelectorAll("input,select");
  search.required = false;
  if (merchant) search.value = merchant;
  const metrics = el("div", { class: "metrics" });
  const tests = {
    "All records": () => true, "Need approval": x => x.row.status === "pending approval",
    "Review replies": x => ["received", "processed"].includes(x.row.status), "Confirm promises": x => x.row.status === "pending",
    "Due soon": x => x.flags.includes("Due soon"), "Missed dates": x => x.flags.includes("Missed date"),
    "Missing evidence": x => x.flags.includes("Missing evidence"), "Verify evidence": x => x.row.status === "delivered",
    "Follow-ups due": x => x.flags.some(f => ["Overdue follow-up", "Due today"].includes(f)),
    "Escalations": x => x.row.status === "pending review",
  };
  let selected = "All records";
  function render() {
    const matches = t => [t.merchant, t.name, t.case_id].join(" ").toLowerCase().includes(search.value.trim().toLowerCase());
    const filtered = records.filter(x => matches(x.t) && (queue.value === "all" || x.section === queue.value)
      && (status.value === "all" || x.row.status === status.value));
    metrics.replaceChildren(...Object.entries(tests).map(([label, test]) => {
      const b = el("button", { class: "metric", "aria-pressed": String(selected === label) },
        el("strong", {}, filtered.filter(x => x.t.current && test(x)).length), label);
      b.onclick = () => { selected = label; render(); };
      return b;
    }));
    results.replaceChildren();
    if (search.value.trim() && !source) {
      const timeline = filtered.filter(x => x.row.body && x.row.at && tests[selected](x))
        .sort((a, b) => b.row.at.localeCompare(a.row.at));
      if (timeline.length) results.append(el("section", { class: "card column" },
        el("h2", {}, "Communication timeline"), timeline.map(({ t, row }) =>
          details(time(row.at) + " · " + t.case_id + " · " + row.direction + " · " + row.subject,
            small(row.status), el("p", {}, row.body)))));
    }
    for (const t of threads.filter(matches)) {
      const rows = filtered.filter(x => x.t === t && tests[selected](x) && (t.current || selected === "All records"));
      if (!rows.length && !source) continue;
      const act = (a, r) => openForm(box, t, a, r, refresh);
      const path = t.source === "health" ? "#/health/" + t.merchant : "#/case/" + t.case_id;
      const sent = t.case_messages.length
        ? small("This merchant's exchange happens on the case page and is shown below. Prepare a draft here only for a new message.")
        : "";
      const history = [...t.events].reverse().map(e => {
        const output = el("div", {});
        return el("li", {}, commands[e.action] + " · " + e.actor + " · " + time(e.at), small(e.reason),
          button("Revision " + e.version, async () => {
            try { output.replaceChildren(raw(await api("GET", url + "/" + t.id + "?version=" + e.version))); }
            catch (err) { output.textContent = err.message; }
          }), output);
      });
      results.append(el("section", { class: "card column" }, el("h2", {}, t.name + " · " + t.merchant),
        small([t.band, t.source, t.case_id, t.current ? "Local simulation" : "Historical · read-only"].join(" · ")),
        el("p", {}, t.finding), sent, group(link(path, "QualityCase & action plans"),
          source ? link("#/operations", "All conversations") : t.current ? link(route(t), "Open conversation") : "",
          source ? link("#/operations/merchant/" + t.merchant, "Merchant timeline") :
          button("Merchant timeline", () => { search.value = t.merchant; queue.value = status.value = "all"; selected = "All records"; render(); })),
        t.current && allowed("draft") ? group(button("Prepare draft", () => act("draft"), true), button("Register reply", () => act("receive"))) : "",
        ...rows.map(x => entry(t, x.row, x.section, act)),
        details("Sent from this screen · " + t.outbox.length, raw(t.outbox)),
        details("Audit history · " + history.length, el("ol", {}, history))));
    }
    if (!results.childNodes.length) results.append(el("section", { class: "card" },
      el("h2", {}, "No matching conversations"), el("p", {}, "Start from a merchant case or an open health investigation."),
      group(link("#/health", "Merchant Health"), link("#/case/QC-CATALOG-01-M-928E726A", "Seeded merchant case"))));
  }
  filters.oninput = () => { selected = "All records"; render(); };
  render();
  return [el("div", { class: "ops plans column" }, el("h1", {}, "Merchant Operations"),
    small(`Actions for ${who(role())} only. Local simulation · UTC dates · A promise requires independent verification.`),
    note ? el("p", { class: "success", role: "status" }, note) : "",
    metrics, el("section", { class: "card column" }, filters, group(button("Refresh", () => refresh()), link("#overview", "Control Tower"))),
    box, results)];
}
