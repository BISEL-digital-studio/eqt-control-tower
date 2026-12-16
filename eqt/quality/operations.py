"""One merchant conversation per pinned QualityCase. All decisions are local."""
from datetime import date
from itertools import combinations
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid4, uuid5

from pydantic import Field, StringConstraints

from eqt.agents import merchant_comms, reply_reader
from eqt.comms.transport import LocalOutbox
from eqt.gate import approval
from eqt import auth
from eqt.quality.actions import Conflict, Request, Short, Source, Text
from eqt.quality.case import Approval

Body = Annotated[str, StringConstraints(min_length=1, max_length=12000)]


class Operation(Request):
    source: Source
    case_id: Short
    revision: Short
    version: int = Field(strict=True, ge=0)
    action: Literal["draft", "edit", "submit", "approve", "reject", "dispatch", "receive",
                    "process", "acknowledge", "confirm", "dismiss", "link", "dispute", "withdraw", "deliver",
                    "verify", "reopen", "schedule", "complete", "escalate", "review"]
    reason: Text
    target: Short | None = None
    subject: Short | None = None
    body: Body | None = None
    kind: Short | None = None
    plan_id: Short | None = None
    task_id: Short | None = None
    owner: Short | None = None
    reminder: date | None = None


def require(condition, message="Unavailable operation. Refresh and check the current status."):
    if not condition:
        raise Conflict(message)


def uid():
    return uuid4().hex


def thread(case, source, revision, merchant):
    return dict(id=uuid5(NAMESPACE_URL, f"{source}/{case.case_id}/{revision}").hex, merchant=case.scope, name=merchant["merchant_name"],
                band=merchant["current"]["band"], source=source, revision=revision,
                case_id=case.case_id, finding=case.title, version=0, messages=[], commitments=[],
                reminders=[], escalations=[], events=[], outbox=[])


def find(rows, key):
    row = next((r for r in rows if r["id"] == key), None)
    require(row, "Unknown or unrelated record.")
    return row


def task_for(plans, pid, tid):
    plan = next((p for p in plans if p.id == pid), None)
    require(plan, "Choose a plan from this case revision.")
    task = next((t for t in plan.tasks if t.id == tid), None)
    require(task and task.status != "cancelled", "Choose a valid task.")
    return task


def normalized(value):
    return " ".join(value.casefold().split())


def request_scope(request):
    """Resolve each attribute independently from the immutable, dispatched request."""
    if not request or request["status"] != "simulated sent":
        return None, None
    fields = {"requested document": set(), "requested deliverable": set()}
    for line in request["body"].splitlines():
        label, separator, value = line.partition(":")
        key = normalized(label)
        if separator and key in fields:
            fields[key].add(normalized(value))

    # A narrow, explicit single-document request corroborated by the original plan.
    objective = normalized(request.get("original_objective", ""))
    if (objective and normalized(request["subject"]) == objective
            and normalized(request["body"]) == "please send only the " + objective):
        fields["requested document"].add(objective)

    def unambiguous(values):
        return (next(iter(values)) or None) if len(values) == 1 else None

    return unambiguous(fields["requested document"]), unambiguous(fields["requested deliverable"])


def promise_identity(promise, messages):
    """The conversation bounds merchant and revision. IDs only locate original evidence."""
    reply = messages.get(promise.get("message_id"))
    request = messages.get(reply.get("reply_to")) if reply else None
    return normalized(promise["quote"]), promise["due"], *request_scope(request)


def distinct_promises(left, right):
    """An unknown scope cannot establish a difference. Missing dates are explicit values."""
    if left[:2] != right[:2]:
        return True
    return any(a is not None and b is not None and a != b for a, b in zip(left[2:], right[2:]))


def flags(data, today, plans):
    result = {}
    for p in data["commitments"]:
        state = p["status"]
        labels = []
        if state == "confirmed":
            labels.append("Missing evidence")
            if p["due"]:
                days = (date.fromisoformat(p["due"]) - today).days
                if days < 0:
                    labels.append("Missed date")
                elif days <= 3:
                    labels.append("Due soon")
        if state == "disputed":
            labels.append("Disputed")
        if state == "delivered":
            labels.append("Awaiting verification")
        if p.get("task_id"):
            try:
                task = task_for(plans, p["plan_id"], p["task_id"])
                if any(q["id"] != p["id"] and q.get("task_id") == task.id
                       and q["status"] in {"confirmed", "delivered"} and q["due"] and p["due"]
                       and q["due"] != p["due"] for q in data["commitments"]):
                    labels.append("Conflicting promises")
                if task.attempt != p["attempt"]:
                    labels.append("Task reopened")
                if p["due"] and task.due_at.date().isoformat() != p["due"]:
                    labels.append("Task date differs")
            except Conflict:
                labels.append("Task unavailable")
        result[p["id"]] = labels
    current = {key for key, labels in result.items() if "Missed date" in labels}
    historical = {e["target"] for e in data["escalations"] if "Missed date" in e["triggers"]}
    missed_ids = current | historical
    messages = {m["id"]: m for m in data.get("messages", [])}
    missed = {promise_identity(p, messages) for p in data["commitments"] if p["id"] in missed_ids}
    if any(distinct_promises(a, b) for a, b in combinations(missed, 2)):
        for key in current:
            result[key].append("Repeated misses")
    for r in data["reminders"]:
        if r["status"] == "scheduled":
            result[r["id"]] = ["Overdue follow-up" if r["due"] < today.isoformat()
                               else "Due today" if r["due"] == today.isoformat() else "Upcoming"]
    return result


def decide(case, cmd, role):
    proxy = case.model_copy(deep=True)
    proxy.action = None
    proxy.approval = Approval(required=True, decision="pending")
    approval.decide(proxy, cmd.action == "approve", cmd.actor, role)
    return proxy.approval.decision


def communicate(data, cmd, case, plans, event, today):
    action = cmd.action
    rows = data["messages"]
    if action in {"draft", "receive"}:
        pid = cmd.plan_id
        plan = None
        if action == "draft":
            plan = next((p for p in plans if p.id == pid), None)
            require(not pid or plan)
            require(cmd.kind in merchant_comms.REQUESTS)
            sent = [m for m in rows if m["status"] == "simulated sent"]
            promises = [p for p in data["commitments"] if p["status"] == "confirmed"]
            if cmd.kind in {"reminder", "missed"}:
                label = "Missed date" if cmd.kind == "missed" else "Due soon"
                alerts = flags(data, today, plans)
                promises = [p for p in promises if label in alerts[p["id"]]]
                require(promises, "No matching confirmed deadline.")
            draft = merchant_comms.operations_draft(case, data["band"], plan, sent, promises, cmd.kind)
            subject, body = draft.subject, draft.body
            require(len(body) <= 12000, "Too much context. Choose a smaller plan or resolve earlier promises.")
        else:
            require(cmd.subject and cmd.body and cmd.body.strip())
            if cmd.target:
                parent = find(rows, cmd.target)
                require(parent["status"] == "simulated sent")
                pid = parent["plan_id"]
            subject, body = cmd.subject, cmd.body
        msg = dict(id=uid(), direction="inbound" if action == "receive" else "outbound",
                   status="received" if action == "receive" else "draft", at=event["at"],
                   subject=subject, body=body, plan_id=pid, reply_to=cmd.target, revision=1,
                   approval=None, reading=[])
        if plan:
            msg["original_objective"] = plan.objective
        rows.append(msg)
        event["target"] = msg["id"]
        return
    msg = find(rows, cmd.target)
    state = msg["status"]
    if action == "process":
        require(state == "received")
        msg.update(status="processed", reading=reply_reader.operations_reading(msg["body"]))
        for row in msg["reading"]:
            if row["candidate"]:
                data["commitments"].append(dict(id=uid(), message_id=msg["id"], **row,
                    status="pending", plan_id=msg["plan_id"], task_id=None, evidence=None))
    elif action == "acknowledge":
        require(state == "processed")
        msg.update(status="reviewed", review=event)
    elif action == "edit":
        require(state in {"approved", "pending approval", "rejected", "draft"})
        require(cmd.subject and cmd.body and cmd.body.strip())
        msg.update(subject=cmd.subject, body=cmd.body, revision=msg["revision"] + 1,
                   approval=None, status="draft")
    elif action == "submit":
        require(state == "draft")
        msg["status"] = "pending approval"
    elif action in {"approve", "reject"}:
        require(state == "pending approval")
        decision = decide(case, cmd, event["role"])
        msg.update(status=decision, approval=dict(**event, decision=decision, revision=msg["revision"]))
    else:
        require(state == "approved")
        data["outbox"].append(LocalOutbox.simulated_record(data, msg, event))
        msg["status"] = "simulated sent"


def require_unique_promise(data, promise):
    messages = {m["id"]: m for m in data.get("messages", [])}
    identity = promise_identity(promise, messages)
    require(not any(other is not promise and other["status"] in {"confirmed", "delivered", "verified"}
                    and not distinct_promises(promise_identity(other, messages), identity)
                    for other in data["commitments"]), "Already confirmed. Review the earlier promise.")


def commitment(data, cmd, plans, event):
    p = find(data["commitments"], cmd.target)
    action = cmd.action
    state = p["status"]
    if action in {"confirm", "dismiss"}:
        require(state == "pending")
        if action == "confirm":
            require_unique_promise(data, p)
            p["confirmation"] = event
        p["status"] = "confirmed" if action == "confirm" else "dismissed"
    elif action == "link":
        require(state in {"confirmed", "delivered"})
        source = find(data["messages"], p["message_id"])
        require(not source["plan_id"] or source["plan_id"] == cmd.plan_id,
                "Choose a task from the plan that requested this commitment.")
        task = task_for(plans, cmd.plan_id, cmd.task_id)
        require((p["task_id"], p.get("attempt")) != (task.id, task.attempt), "Already linked.")
        p.update(plan_id=cmd.plan_id, task_id=task.id, attempt=task.attempt)
    elif action == "deliver":
        require(state == "confirmed")
        source = find(data["messages"], p["message_id"])
        require(cmd.reason.casefold() not in {p["quote"].casefold(), source["body"].strip().casefold()},
                "Supply separate evidence.")
        p.update(status="delivered", evidence=cmd.reason, reporter=cmd.actor, delivered_at=event["at"])
    elif action == "verify":
        require(state == "delivered" and p["evidence"])
        workers = [p["reporter"]]
        if p["task_id"]:
            task = task_for(plans, p["plan_id"], p["task_id"])
            require(task.status == "verified" and task.attempt == p["attempt"],
                    "Verify the linked task in Action plans first. Relink after reopening.")
            workers.extend([task.executor, task.reporter, task.submitter])
        require(cmd.actor.casefold() not in {name.casefold() for name in workers},
                "A different operator must verify.")
        require(cmd.reason.casefold() not in {p["quote"].casefold(), p["evidence"].casefold()},
                "Record an independent check.")
        p.update(status="verified", verification=event)
    elif action == "reopen":
        require(state in {"verified", "delivered", "disputed"})
        require_unique_promise(data, p)
        p.update(status="confirmed", evidence=None, reporter=None, delivered_at=None, verification=None)
    else:
        require(state in {"confirmed", "delivered"} or (state == "disputed" and action == "withdraw"))
        p["status"] = "withdrawn" if action == "withdraw" else "disputed"


def apply(data, cmd, case, plans, now, role):
    action = cmd.action
    allowed = {"draft": {"kind", "plan_id"}, "receive": {"target", "subject", "body"},
               "edit": {"target", "subject", "body"}, "link": {"target", "plan_id", "task_id"},
               "schedule": {"target", "owner", "reminder"}}
    extras = cmd.model_dump(exclude_none=True).keys() - {
        "source", "revision", "case_id", "version", "request_id", "actor", "reason", "action"}
    require(extras <= allowed.get(action, {"target"}), "Unexpected operation fields.")
    today = now.date()
    me = auth.current_id()
    authored = {"approve": {"draft", "edit", "submit"}, "reject": {"draft", "edit", "submit"},
                "verify": {"deliver"}, "review": {"escalate"}}.get(action, set())
    if me is not None:
        for past in data["events"]:
            if past["action"] in authored and past.get("target") == cmd.target:
                require(past.get("actor_id") not in (None, me), "You cannot approve or verify your own work.")
    event = dict(version=data["version"] + 1, actor=cmd.actor, actor_id=me, role=role, at=now.isoformat(),
                 action=action, target=cmd.target, reason=cmd.reason)
    if action in {"draft", "receive", "edit", "submit", "approve", "reject", "dispatch", "process", "acknowledge"}:
        communicate(data, cmd, case, plans, event, today)
    elif action == "schedule":
        parent = find(data["messages"] + data["commitments"], cmd.target)
        require(cmd.owner and cmd.reminder and cmd.reminder >= today, "Choose today or later and an owner.")
        require(not any(r["target"] == cmd.target and r["status"] == "scheduled"
                        and r["due"] == cmd.reminder.isoformat() for r in data["reminders"]),
                "Already scheduled for that day.")
        reminder = dict(id=uid(), target=cmd.target, due=cmd.reminder.isoformat(), owner=cmd.owner,
                        reason=cmd.reason, status="scheduled", plan_id=parent["plan_id"],
                        message_id=parent.get("message_id", parent["id"]), task_id=parent.get("task_id"))
        data["reminders"].append(reminder)
        event["target"] = reminder["id"]
    elif action == "complete":
        r = find(data["reminders"], cmd.target)
        require(r["status"] == "scheduled")
        r.update(status="completed", completion=event)
    elif action == "escalate":
        row = find(data["commitments"] + data["reminders"], cmd.target)
        triggers = [f for f in flags(data, today, plans).get(cmd.target, [])
                    if f not in {"Due soon", "Upcoming", "Due today"}]
        require(triggers and not any(e["target"] == cmd.target and e["status"] == "pending review"
                                     for e in data["escalations"]), "No new escalation available.")
        item = dict(id=uid(), target=cmd.target, triggers=triggers, previous=row["status"],
                    at=event["at"], message_id=row["message_id"], plan_id=row["plan_id"],
                    task_id=row["task_id"], status="pending review", reason=cmd.reason)
        data["escalations"].append(item)
        event["target"] = item["id"]
    elif action == "review":
        item = find(data["escalations"], cmd.target)
        require(item["status"] == "pending review")
        require(role in approval.APPROVER_ROLES, "Operations lead required.")
        item.update(status="reviewed", review=event)
    else:
        commitment(data, cmd, plans, event)
    data["version"] += 1
    data["events"].append(event)
