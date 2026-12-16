// Plan data is isolated by source, case ID and immutable evidence revision.
import { api } from "./api.js";
import { el, mark } from "./ui.js";
import { outcomesPanel } from "./outcomes.js";
import { actor as currentActor, signature, role } from "./identity.js";

const names = { edit_plan: "Edit plan", add: "Add task", edit: "Edit task", submit: "Request approval",
  approve: "Approve task", reject: "Reject task", start: "Start work", block: "Block",
  resume: "Resume", report: "Report work", evidence: "Submit evidence", review: "Review evidence",
  verify: "Verify completion", fail: "Fail verification", reopen: "Reopen", escalate: "Flag escalation",
  cancel: "Cancel task" };
const prompts = { report: "Execution notes", evidence: "Execution evidence or local record reference",
  review: "Independent review findings", verify: "Verification evidence against the acceptance criterion",
  fail: "Failed checks and verification evidence", escalate: "Reason for local escalation to the operations lead" };
const status = s => s.replaceAll("_", " ");
const muted = s => el("p", { class: "small" }, s);
const json = x => el("pre", {}, JSON.stringify(x, null, 2));
const group = (...nodes) => el("div", { class: "actions" }, ...nodes);
const more = (title, ...nodes) => el("details", {}, el("summary", {}, title), ...nodes);
function button(label, fn, primary = false) {
  const b = el("button", { class: primary ? "btn primary" : "btn", type: "button" }, label);
  b.onclick = fn;
  return b;
}

function field(title, value = "", type = "text", options = []) {
  const control = type === "select" ? el("select", {}, options.map(o => el("option", { value: o }, o)))
    : type === "textarea" ? el("textarea", { maxlength: "1500", rows: "3" })
    : el("input", { type, maxlength: "120" });
  control.required = true;
  control.value = value;
  return { node: el("label", { class: "label" }, title, control), control,
    get: () => control.value.trim() };
}

function localTime(date) {
  const d = new Date(date);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function outline(p) {
  const title = field("Objective", p.objective), why = field("Rationale", p.rationale, "textarea");
  return { node: el("div", { class: "column" }, title.node, why.node),
    get: () => ({ objective: title.get(), rationale: why.get() }) };
}

function editor(t, data, reset = false) {
  const teams = data.teams.filter(x => x !== "Merchant" || data.scope.startsWith("M-"));
  const priority = field("Priority", t.priority, "select", Object.keys(data.hours));
  const owner = field("Responsible party", t.owner, "select", teams);
  const title = field("Task title", t.title);
  const desc = field("Description", t.description, "textarea");
  const check = field("Acceptance criterion", t.criterion, "textarea");
  const due = field("Due · local time", localTime(t.due_at), "datetime-local");
  priority.control.onchange = () => {
    due.control.value = localTime(Date.now() + data.hours[priority.get()] * 3600000);
  };
  if (reset) priority.control.onchange();
  const node = el("div", { class: "plan-editor column" }, title.node, desc.node,
    el("div", { class: "plan-fields" }, owner.node, priority.node, due.node), check.node);
  return { node, get: () => ({ title: title.get(), description: desc.get(), criterion: check.get(),
    owner: owner.get(), priority: priority.get(), due_at: new Date(due.get()).toISOString() }) };
}

function snapshotButton(pid, version, label) {
  const box = el("div", {});
  const b = button(label, async () => {
    if (box.childNodes.length) { box.replaceChildren(); return; }
    try {
      const result = await api("GET", "/api/plans/" + pid + (version ? "?version=" + version : ""));
      box.replaceChildren(json(version ? result.plan : result.baseline));
    } catch (e) { box.replaceChildren(muted(e.message)); }
  });
  return el("div", {}, b, box);
}

export function plansPanel(source, caseId, shownAbove = null) {
  const panel = el("section", { class: "card plans column", "aria-label": "Corrective action plans" });
  const content = el("div", { class: "column" });
  const message = el("p", { role: "status", class: "small" });
  const formBox = el("div", {});
  const url = "/api/plans?" + new URLSearchParams({ source, case_id: caseId });
  let data;
  panel.append(el("h2", {}, "Corrective action plans"),
    muted("Local simulation · Every task requires approval. No messages or configuration changes leave this workspace."),
    message, formBox, content);

  function form(label, nodes, endpoint, payload) {
    const error = el("p", { class: "problem", role: "alert" });
    const save = el("button", { type: "submit", class: "btn primary" }, label);
    const f = el("form", { class: "column" }, el("h3", {}, label), ...nodes,
      signature(), muted("Approval and verification need someone other than the author or the person who did the work."),
      error, group(save, button("Dismiss", () => formBox.replaceChildren())));
    let requestId = crypto.randomUUID();
    f.oninput = () => { requestId = crypto.randomUUID(); };
    f.onsubmit = async e => {
      e.preventDefault();
      if (save.disabled) return;
      save.disabled = true;
      error.textContent = "";
      try {
        await api("POST", endpoint, { ...payload(), actor: currentActor(), request_id: requestId });
        formBox.replaceChildren();
        await refresh(label + " · saved");
        panel.scrollIntoView();
      } catch (err) {
        error.textContent = err.message;
        save.disabled = false;
      }
    };
    formBox.replaceChildren(f);
    f.scrollIntoView();
  }

  function create() {
    const existing = data.plans.some(item => item.current);
    const fields = outline(existing ? { ...data.proposal.plan, objective: "" } : data.proposal.plan);
    const tasks = existing ? [editor({ ...data.proposal.tasks[0], title: "", description: "", criterion: "" }, data)]
      : data.proposal.tasks.map(t => editor(t, data));
    const list = el("div", { class: "column" });
    function update() {
      list.replaceChildren(...tasks.map(t => el("div", {}, t.node, tasks.length > 1 ?
        button("Remove task", () => { tasks.splice(tasks.indexOf(t), 1); update(); }) : "")));
    }
    update();
    form("Create draft plan", [muted(existing ? "Add a distinct workstream for this case. Active task titles must be unique per owner." :
      "Suggested from the saved finding. Review the scope, tasks and deadlines before saving."),
      fields.node, list, button("Include another task", () => {
        tasks.push(editor({ ...data.proposal.tasks[0], title: "", description: "", criterion: "" }, data));
        update();
      })], "/api/plans", () => ({ source, case_id: caseId, revision: data.revision,
        plan: fields.get(), tasks: tasks.map(t => t.get()) }));
  }

  function command(p, action, task) {
    const reason = field(prompts[action] || "Reason", "", "textarea");
    const nodes = [muted(p.objective + (task ? " · " + task.title : ""))];
    const fields = action === "edit_plan" ? outline(p) : null;
    const work = ["edit", "reopen", "add"].includes(action) ? editor(task ||
      { ...data.proposal.tasks[0], title: "", description: "", criterion: "" }, data, action === "reopen") : null;
    if (fields) nodes.push(fields.node);
    if (work) nodes.push(work.node);
    if (task) nodes.push(el("p", {}, task.description), muted("Check · " + task.criterion),
      muted(task.owner + " · " + task.priority + " · " + new Date(task.due_at).toLocaleString()));
    if (task?.execution_notes) nodes.push(el("p", {}, "Work report · " + task.execution_notes));
    if (task?.review_notes) nodes.push(el("p", {}, "Review · " + task.review_notes));
    if (task?.evidence) nodes.push(el("p", {}, "Submitted evidence · " + task.evidence));
    if (action === "reopen") nodes.push(muted("Starts a new attempt requiring fresh approval. Past evidence stays in history."));
    nodes.push(reason.node);
    const effective = field("Effective time · simulated, needed for outcome measurement (kept as a UTC date)", "", "datetime-local");
    effective.control.required = false;
    if (action === "report") nodes.push(effective.node);
    form(names[action], nodes, "/api/plans/" + p.id + "/commands", () => ({
      action, version: p.version, task_id: task?.id, reason: reason.get(), task: work?.get(), plan: fields?.get(),
      effective_at: effective.get() ? new Date(effective.get()).toISOString() : null,
    }));
  }

  function taskRow(t, item) {
    const actions = item.commands[t.id];
    const tone = t.status === "verified" ? "good" : ["failed", "blocked"].includes(t.status) ? "failed" : "progress";
    return el("div", { class: "plan-task" },
      el("div", { class: "marks" }, mark(tone, status(t.status)),
        item.overdue.includes(t.id) ? mark("critical", "Overdue") : "",
        t.escalated ? mark("high", "Escalation flagged") : ""),
      el("strong", {}, t.title), muted(t.owner + " · " + t.priority + " · Due " +
        new Date(t.due_at).toLocaleString() + " · Attempt " + t.attempt),
      el("p", {}, t.description), muted("Verify · " + t.criterion),
      t.decision ? muted("Decision · " + t.decision.decision + " by " + t.decision.by) : "",
      t.execution_notes ? el("p", {}, "Work report · " + t.reporter + " · " + t.execution_notes) : "",
      t.evidence ? el("p", {}, "Evidence · " + t.evidence) : "",
      t.review_notes ? el("p", {}, "Review · " + t.reviewer + " · " + t.review_notes) : "",
      t.verification_result ? el("p", {}, "Verification " + t.verification_result + " · " + t.verifier + " · " + t.verification_evidence) : "",
      group(...actions.map(a => button(names[a], () => command(item.plan, a, t),
        ["submit", "approve", "start", "report", "evidence", "review", "verify"].includes(a)))));
  }

  function planCard(item) {
    const { plan: p, summary: s } = item;
    const audit = [...item.events].reverse().map(e => el("li", {},
      el("strong", {}, (names[e.action] || "Created") + (e.title ? " · " + e.title : "")),
      muted(e.actor + " · " + e.role + " · " + new Date(e.at).toLocaleString()),
      el("p", {}, e.reason), snapshotButton(p.id, e.version, "Revision " + e.version)));
    return el("article", { class: "plan-entry" }, el("h3", {}, p.objective),
      muted("Created " + new Date(p.created_at).toLocaleString() + " · Revision " + p.version +
        " · " + (item.current ? s.status : "Historical source · read-only")),
      el("p", {}, p.rationale),
      el("div", { class: "marks" }, mark("good", s.verified + "/" + s.total + " verified"),
        mark("progress", s.open + " open"), mark(s.blocked ? "high" : "idle", s.blocked + " blocked"),
        mark(s.overdue ? "critical" : "idle", s.overdue + " overdue")),
      snapshotButton(p.id, null, "Source case and evidence"),
      ...p.tasks.map(t => taskRow(t, item)),
      group(role() === "analyst" && item.current && s.open ? button("Add task", () => command(p, "add")) : "",
        role() === "analyst" && item.current && s.status === "draft" ? button("Edit plan", () => command(p, "edit_plan")) : ""),
      more("Decision and evidence history", el("ol", { class: "history" }, audit)),
      p.source !== "health" && p.case_id.startsWith("QC-CATALOG-01-M-") && p.id !== shownAbove ? outcomesPanel(p.id) : "");
  }

  async function refresh(note = "") {
    message.textContent = "Loading plans…";
    try {
      data = await api("GET", url);
      message.textContent = note || (data.plans.length ? "" : "No plans for this case yet.");
      content.replaceChildren(data.scope.startsWith("M-") ?
        el("a", { href: "#/operations/" + source + "/" + caseId }, "Merchant Operations →") : "",
        group(role() === "analyst" ? button("Propose action plan", create, true) : "",
        button("Refresh plans", () => { formBox.replaceChildren(); refresh(); })),
        ...data.plans.map(planCard));
    } catch (e) {
      message.textContent = e.message;
      content.replaceChildren(button("Retry plans", () => refresh()));
    }
  }
  refresh();
  return panel;
}
