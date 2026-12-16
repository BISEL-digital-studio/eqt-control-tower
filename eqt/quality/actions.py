"""Local corrective work. Approval never authorises external effects."""
from datetime import datetime, timedelta
from typing import Annotated, Literal, get_args
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from eqt.gate import approval
from eqt.quality.case import Approval, CorrectiveAction, QualityCase

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120,
                                        pattern=r"^[^\x00-\x1f]+$")]
Source = Literal["health", "recorded", "walkthrough"]
Priority = Literal["P1", "P2", "P3", "P4"]
HOURS = {"P1": 24, "P2": 72, "P3": 168, "P4": 336}
Team = Literal["Merchant Ops", "Content", "CS Ops", "Engineering", "Product", "Merchant"]
TEAMS = get_args(Team)


class Conflict(Exception):
    pass


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Outline(Model):
    objective: Short
    rationale: Text


class Work(Model):
    title: Short
    description: Text
    owner: Team
    priority: Priority
    due_at: datetime
    criterion: Text


class Task(Work):
    id: str
    status: str = "draft"
    attempt: int = 1
    approval_required: bool = True
    escalated: bool = False
    decision: Approval | None = None
    executor: str = ""
    reporter: str = ""
    submitter: str = ""
    reviewer: str = ""
    review_notes: str = ""
    verifier: str = ""
    execution_notes: str = ""
    evidence: str = ""
    verification_evidence: str = ""
    verification_result: str = ""
    effective_at: datetime | None = None
    execution_mode: Literal["local_simulation"] = "local_simulation"
    reported_at: datetime | None = None


class Request(Model):
    actor: Short
    request_id: Short


class Create(Request):
    source: Source
    case_id: Short
    revision: Short
    plan: Outline
    tasks: list[Work] = Field(min_length=1, max_length=20)


class Command(Request):
    version: int = Field(strict=True, ge=1)
    action: Literal["edit_plan", "add", "edit", "submit", "approve", "reject", "start",
                    "block", "resume", "report", "evidence", "review", "verify", "fail",
                    "reopen", "escalate", "cancel"]
    reason: Text
    task_id: Short | None = None
    plan: Outline | None = None
    task: Work | None = None
    effective_at: datetime | None = None


class ActionPlan(Outline):
    id: str
    source: Source
    case_id: str
    revision: str
    created_at: datetime
    version: int
    tasks: list[Task]


# The client renders the available commands, but only the server authorises them.
NEXT = {
    "draft": {"edit": "draft", "submit": "pending_approval"},
    "pending_approval": {"approve": "approved", "reject": "rejected"},
    "approved": {"start": "in_progress"},
    "in_progress": {"block": "blocked", "report": "reported"},
    "blocked": {"resume": "in_progress", "reopen": "reopened"},
    "reported": {"evidence": "submitted", "reopen": "reopened"},
    "submitted": {"review": "reviewed", "fail": "failed"},
    "reviewed": {"verify": "verified", "fail": "failed"},
    "failed": {"reopen": "reopened"},
    "verified": {"reopen": "reopened"},
    "rejected": {"reopen": "reopened"},
    "reopened": {"edit": "reopened", "submit": "pending_approval"},
    "cancelled": {},
}
FINISHED = {"verified", "cancelled"}


def available(task, now):
    actions = dict(NEXT[task.status])
    if task.status not in FINISHED:
        actions["cancel"] = "cancelled"
        if task.due_at < now:
            actions["reopen"] = "reopened"
        if not task.escalated and (task.due_at < now or task.status in {"blocked", "failed"}):
            actions["escalate"] = task.status
    return actions


def summary(plan, now):
    tasks = plan.tasks
    active = [t for t in tasks if t.status not in FINISHED]
    done = sum(t.status == "verified" for t in tasks)
    if not active:
        status = "verified" if done == len(tasks) else "cancelled" if not done else "partial"
    elif done:
        status = "partial"
    elif all(t.status == "draft" for t in tasks):
        status = "draft"
    else:
        status = "open"
    return dict(status=status, verified=done, total=len(tasks), open=len(active),
                blocked=sum(t.status == "blocked" for t in active),
                overdue=sum(t.due_at < now for t in active))


def proposal(case, now, remaining_ids=()):
    priority = {"critical": "P1", "high": "P2", "medium": "P3"}.get(case.severity, "P4")

    def work(title, description, owner, criterion):
        return Work(title=title, description=description, owner=owner, priority=priority,
                    due_at=now + timedelta(hours=HOURS[priority]), criterion=criterion)

    detail = case.evidence.details.get("merchant", {})
    drivers = detail.get("drivers", [])
    reason = f"{case.standard_id} · {case.evidence.metric} = {case.evidence.value:,.3f}."
    if drivers:
        reason += " Review " + ", ".join(drivers) + ". Cohort differences do not establish cause."
    elif case.action and case.action.caveat:
        reason += " " + case.action.caveat
    scope = case.scope
    remaining = case.verification.remaining_breaches
    if remaining is not None:
        reason += f" Last configuration check recorded {remaining} remaining breaches."
    checks = [
        work("Investigate the affected records",
             f"Review {scope} against the saved evidence. Document exceptions and uncertainties.",
             "Merchant Ops", "A second reviewer reconciles source IDs and counts with the finding."),
        work("Verify the proposed response",
             case.action.description if case.action else
             "Document the proposed response and any missing evidence. Keep all work local.",
             "Content" if case.signal_type == "policy_misconfig" else "CS Ops",
             "Review the local record against the standard and identify unresolved items."),
    ]
    if drivers:
        recent = detail["current"]
        counts = ", ".join(f"{recent['metrics'][k]['count']} with {k}" for k in drivers)
        checks[0].description = (f"Inspect {scope}'s {recent['orders']} recent orders ({counts}). "
                                 "Trace the affected IDs and document overlap.")
        checks[1].title = "Review the main contributor · " + drivers[0]
        checks[1].description = (f"Investigate {drivers[0]} for {scope}. Compare available cohorts, "
                                 "record uncertainties and propose a local response for review.")
    if remaining_ids:
        ids = ", ".join(remaining_ids)
        checks[0].description = f"Review the outstanding policy flags for {scope}: {ids}."
        checks[1].description = ("Check the simulated correction record for these pending IDs only: "
                                 f"{ids}. Do not assume the merchant agreed to a change.")
        checks[1].criterion = "Reconcile every listed ID with the overlay and document any open breach."
    return dict(plan=Outline(objective=f"Review {case.standard_id} for {scope}"[:120],
                             rationale=reason), tasks=checks)


def new_task(work, case, now, old=None, reopen=False):
    if not work or not work.due_at.tzinfo or work.due_at <= now:
        raise Conflict("Provide a future deadline with time zone.")
    if work.owner == "Merchant" and not case.scope.startswith("M-"):
        raise Conflict("Merchant assignment needs a merchant-scoped case.")
    return Task(**work.model_dump(), id=old.id if old else uuid4().hex,
                attempt=old.attempt + int(reopen) if old else 1,
                status="reopened" if reopen or (old and old.status == "reopened") else "draft")


def decide(task, case, command, role):
    # Isolate the task approval from any decision on the parent case.
    proxy = case.model_copy(deep=True)
    proxy.action = CorrectiveAction(description=task.description, owner=task.owner)
    proxy.approval = Approval(required=True, decision="pending", reasons=["Local task review"])
    approval.decide(proxy, command.action == "approve", command.actor, role)
    task.decision = proxy.approval


def apply(plan, cmd, case: QualityCase, now, role):
    action = cmd.action
    if (cmd.effective_at is not None and
            (action != "report" or not cmd.effective_at.tzinfo or cmd.effective_at > now)):
        raise Conflict("Only a work report can record a past or current effective time.")
    if ((action == "edit_plan") != (cmd.plan is not None)
            or (action in {"edit", "reopen", "add"}) != (cmd.task is not None)
            or (action not in {"edit_plan", "add"}) != (cmd.task_id is not None)):
        raise Conflict("Incorrect task or plan fields for this operation.")
    if action in {"edit_plan", "add"}:
        if action == "edit_plan":
            if not cmd.plan or any(t.status != "draft" for t in plan.tasks):
                raise Conflict("Plan edits require all tasks to be in draft.")
            plan.objective, plan.rationale = cmd.plan.objective, cmd.plan.rationale
        else:
            if all(t.status in FINISHED for t in plan.tasks):
                raise Conflict("This plan is finished.")
            plan.tasks.append(new_task(cmd.task, case, now))
        return
    task = next((t for t in plan.tasks if t.id == cmd.task_id), None)
    transitions = available(task, now) if task else {}
    if action not in transitions:
        raise Conflict("This transition is unavailable. Refresh the plan.")
    if action in {"edit", "reopen"}:
        plan.tasks[plan.tasks.index(task)] = new_task(cmd.task, case, now, task, action == "reopen")
        return
    if action in {"submit", "approve"} and task.due_at <= now:
        raise Conflict("Reopen or edit the task with a future deadline.")
    if action in {"approve", "reject"}:
        decide(task, case, cmd, role)
    if action in {"start", "resume", "report", "evidence", "review", "verify", "fail"}:
        if not task.decision or task.decision.decision != "approved":
            raise Conflict("A human decision is required for this attempt.")
    if action == "start":
        task.executor = cmd.actor
    elif action == "report":
        task.reporter, task.execution_notes = cmd.actor, cmd.reason
        task.reported_at = now
        task.effective_at = cmd.effective_at
    elif action == "evidence":
        task.submitter, task.evidence = cmd.actor, cmd.reason
    elif action in {"review", "verify", "fail"}:
        workers = {s.casefold() for s in (task.executor, task.reporter, task.submitter)}
        if cmd.actor.casefold() in workers:
            raise Conflict("An independent reviewer must assess the execution evidence.")
        if cmd.reason.casefold() in {task.execution_notes.casefold(), task.evidence.casefold()}:
            raise Conflict("Record a separate review finding.")
        if action == "review":
            task.reviewer, task.review_notes = cmd.actor, cmd.reason
        else:
            task.verifier = cmd.actor
            task.verification_evidence = cmd.reason
            task.verification_result = "passed" if action == "verify" else "failed"
    elif action == "escalate":
        task.escalated = True
    task.status = transitions[action]


def interventions(plan):
    """Export keys for future measurement. Unknown observations are never zero-filled."""
    return [dict(intervention_id=f"{plan.id}/{task.id}/{task.attempt}",
                 baseline_revision=plan.revision, case_id=plan.case_id,
                 mode=task.execution_mode, reported_at=task.reported_at,
                 effective_at=task.effective_at, verification=task.verification_result or None,
                 outcomes=None, cost_usd=None, estimated_savings_usd=None, observed_savings_usd=None,
                 limitation="Local simulation only. No post-intervention observations.")
            for task in plan.tasks if task.reported_at]
