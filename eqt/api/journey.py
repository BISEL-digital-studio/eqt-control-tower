"""One case story, read from the records each module already keeps. Nothing is stored here.

The case, its action plans, its conversation and its measurements stay where they
are. This puts them in order, says what comes next and reports a measured result
without writing it into the case, whose content pins every plan and measurement.
"""
from __future__ import annotations

from fastapi import HTTPException

from eqt import demo
from eqt.api import operations, outcomes, plans, team, workspace
from eqt.quality import action_store, outcome_store
from eqt.quality.actions import HOURS, Conflict, proposal
from eqt.quality.case import QualityCase

VERDICTS = {
    "improved": "Improved vs. comparison", "worsened": "Worsened vs. comparison",
    "inconclusive": "Inconclusive", "insufficient": "Insufficient sample", "pending": "Pending",
    "unknown": "Unknown", "not_observed": "Correction not observed",
    "conflicting": "Conflicting results", "indeterminate": "Indeterminate",
}
STAGES = [("detect", "Detect the issue"), ("investigate", "Investigate"), ("decide", "Decide and approve"),
          ("correct", "Record and verify"), ("measure", "Measure the outcome")]


def evaluated(measured) -> bool:
    """A follow-up that has been judged. A pending one is recorded, not finished."""
    return bool(measured) and measured["verdict"] != "pending"


def still_open(case: dict) -> int:
    """Deals still in breach according to the case itself, not to what was measured."""
    left = case["verification"]["remaining_breaches"]
    return len(case["breach"]["breaching_ids"]) if left is None else left


def source_of() -> str:
    return "walkthrough" if workspace.active() else "recorded"


def _plans(source: str, case_id: str) -> tuple[list, list, list]:
    """Plans pinned to the case as it is now, their events and its conversation's events."""
    try:
        with plans.access() as con:
            revision = plans.resolve(source, case_id)[1]
            current = [action_store.read(con, row["plan_id"])
                       for row in action_store.latest(con, source, case_id)
                       if row["revision"] == revision]
            events = [e for p in current for e in action_store.history(con, p.id)]
            talks = [d for d in operations.rows(con)
                     if (d["source"], d["case_id"], d["revision"]) == (source, case_id, revision)]
            said = [e for d in talks for e in d["events"]]
    except (HTTPException, Conflict):
        return [], [], []
    return current, events, said


def _measured(case: dict, current: list) -> dict | None:
    """The latest evaluated specification on these plans, exactly as measurement reports it."""
    found = []
    for plan in current:
        try:
            listed = outcomes.list_outcomes(plan.id)
        except HTTPException:
            continue
        found += [(item, plan.id) for item in listed["specs"]
                  if item["status"] == "current" and item["measurements"]]
    if not found:
        return None
    item, plan_id = max(found, key=lambda f: f[0]["spec"]["created_at"])
    head = item["headline"]
    verdict = head["verdict"] or head["state"]
    shown = next((m for m in item["measurements"] if m["id"] == head["measurement_id"]), None)
    result = shown["result"] if shown else {}
    cells = result.get("cells")
    rates = [dict(label=m["label"], before=cells["target"]["before"][m["key"]]["rate"],
                  after=cells["target"]["after"][m["key"]]["rate"], difference=m["difference"])
             for m in result.get("metrics") or []] if cells else []
    targets = item["spec"]["target_deal_ids"]
    return dict(verdict=verdict, label=VERDICTS.get(verdict, verdict), synthetic=item["synthetic"],
                observed_on=shown.get("observed_on") if shown else None, deals=len(targets),
                open=still_open(case), plan_id=plan_id,
                rates=rates)


def measured_cases(source: str) -> dict[str, dict]:
    """Every case of this source that has a current measured result."""
    try:
        with plans.access() as con:
            measuring = {action_store.read(con, s["plan_id"]).case_id: None
                         for s in outcome_store.specs(con)
                         if action_store.read(con, s["plan_id"]).source == source}
    except HTTPException:
        return {}
    if not measuring:
        return {}
    cases = workspace.cases() if source == "walkthrough" else plans.artifacts.cases()
    out = {}
    for case in cases:
        if case["case_id"] in measuring:
            result = _measured(case, _plans(source, case["case_id"])[0])
            if result:
                out[case["case_id"]] = result
    return out


def _correction_task(case: dict, current: list) -> tuple:
    """The correction task that counts: a measurable one, else the newest open one."""
    owner = (case["action"] or {}).get("owner")
    tasks = [(p, t) for p in current for t in p.tasks if t.owner == owner and t.status != "cancelled"]
    done = [(p, t) for p, t in tasks if t.status == "verified" and t.effective_at]
    return (done or tasks or [(None, None)])[0]


def _template(case: dict, confirmed: list[str]) -> dict:
    """The one task that records the merchant's correction, built from the case."""
    model = QualityCase.model_validate(case)
    suggested = proposal(model, plans.now())["tasks"][0]
    ids = ", ".join(confirmed)
    held = len(set(model.breach.breaching_ids) - set(confirmed))
    # The page sets the deadline when the task is created, so this stays the same on every read.
    return dict(
        hours=HOURS[suggested.priority],
        plan=dict(objective=f"Correct Final Sale for {model.scope}"[:120],
                  rationale=f"The merchant confirmed {len(confirmed)} deals. {held} stay open."),
        task=dict(title="Correct the confirmed deals", owner=model.action.owner,
                  priority=suggested.priority,
                  description=f"Record the change to {model.action.new_policy} for: {ids}.",
                  criterion="A second person checks every listed deal against the reply."))


# Which simulated role each step belongs to. It decides what a screen shows, not what
# the server permits: every command is still checked by its own rules.
OWNERS = dict(decide="manager", reply="analyst", submit_task="analyst", approve_task="manager", record="analyst",
              verify="reviewer", specify="analyst", followup="analyst", redo="analyst", blocked="analyst")


def _step(key: str, title: str, detail: str, part: str = "") -> dict:
    return dict(key=key, title=title, detail=detail, part=part, role=OWNERS.get(key), due="")


STEPS = [("decide", "Approve or reject the correction"), ("reply", "Review the merchant's reply"),
         ("submit_task", "Submit the correction task"),
         ("approve_task", "Approve the correction task"), ("record", "Record the correction"),
         ("verify", "Verify the correction independently"), ("specify", "Set up the measurement"),
         ("followup", "Run the synthetic follow-up")]


def _steps(case: dict, task, specified, measured, now: str) -> list[dict]:
    """The path for this case as it stands: what is done, whose turn it is, what is left."""
    status = task.status if task else ""
    done = dict(decide=case["approval"]["decision"] in ("approved", "rejected"),
                reply=any(h.startswith("reply read") for h in case["history"]),
                submit_task=status not in {"", "draft", "reopened"},
                approve_task=status in {"approved", "in_progress", "blocked", "reported", "submitted",
                                        "reviewed", "verified", "failed"},
                record=status in {"submitted", "reviewed", "verified"}, verify=status == "verified",
                specify=bool(specified), followup=evaluated(measured))
    current = "submit_task" if status == "rejected" else "record" if now in ("blocked", "redo") else now
    stopped = case["status"] == "rejected"
    return [dict(key=key, label=label, role=OWNERS[key],
                 state="now" if key == current else "done" if done[key] else "skipped" if stopped else "later")
            for key, label in STEPS]


def _completed(case: dict, current: list, task, specified: str | None, measured) -> list[dict]:
    """What each role has finished, in order, in words a person can read back."""
    done = []

    def add(role, did, result):
        done.append(dict(role=role, did=did, result=result))

    decision = case["approval"]["decision"]
    if decision == "approved":
        add("manager", "You approved the correction",
            f"{len(case['approval']['deal_ids'])} deals. The first email is in the local outbox.")
    elif decision == "rejected":
        add("manager", "You rejected the action", "Nothing was sent and no deal was changed.")
    if any(h.startswith("reply read") for h in case["history"]):
        add("analyst", "You processed the merchant's reply",
            f"{case['verification']['remaining_breaches']} deals are still Final Sale. "
            "The follow-up is in the local outbox.")
    if task:
        count = len(case["breach"]["breaching_ids"]) - (case["verification"]["remaining_breaches"] or 0)
        if task.decision and task.decision.decision == "approved":
            add("manager", "You approved the correction task", f"Recording {count} deals is now assigned.")
        if task.decision and task.decision.decision == "rejected":
            add("manager", "You rejected the correction task", "Nothing was recorded. The analyst has to revise it.")
        if task.evidence:
            add("analyst", "You recorded the correction",
                f"{count} deals, effective {task.effective_at:%Y-%m-%d}." if task.effective_at
                else f"{count} deals.")
        if task.verification_result:
            add("reviewer", f"You {'verified' if task.verification_result == 'passed' else 'returned'} "
                            "the correction", task.verification_evidence)
        if task.attempt > 1 and task.status in {"reopened", "pending_approval"}:
            add("analyst", "You reopened the correction", "A new attempt. It needs Dana's approval again.")
    if specified:
        add("analyst", "You set up the measurement", "What will be measured is now locked.")
    if evaluated(measured):
        add("analyst", "You ran the synthetic follow-up", f"Result: {measured['label']}, synthetic data.")
    return done


def _next(mode: str, case: dict, task, measured, specified: bool) -> dict:
    status, replied = case["status"], any(h.startswith("reply read") for h in case["history"])
    if mode == "recorded":
        return _step("start", "Start the walkthrough",
                     "This screen shows a saved run. The walkthrough gives you your own copy to decide on.")
    if status == "rejected":
        return _step("stopped", "Nothing further to do",
                     "The action was rejected. Start over to follow the case to a result.")
    if status == "awaiting_approval":
        return _step("decide", "Decide on the recommended action",
                     "Review the evidence, then approve or reject.", "decision")
    if not replied:
        return _step("reply", "Read the merchant's reply",
                     "The first email is in the local outbox.", "communication")
    if evaluated(measured):
        return _step("done", "The demo steps are complete",
                     f"{measured['deals']} corrected deals were measured. "
                     f"{measured['open']} are still Final Sale and stay open.", "result")
    if task is None or task.status in {"draft", "reopened"}:
        return _step("submit_task", "Submit the correction task",
                     "The analyst puts the confirmed deals forward for approval.")
    if task.status == "rejected":
        return _step("redo", "Revise the rejected task",
                     "The manager did not approve it. Reopen it, then submit it again.")
    if task.status == "pending_approval":
        return _step("approve_task", "Approve the correction task",
                     "Someone other than the submitter approves before anyone records it.")
    if task.status in {"approved", "in_progress", "reported"}:
        return _step("record", "Record the correction", "Say what was changed, when and on what evidence.")
    if task.status in {"submitted", "reviewed"}:
        return _step("verify", "Verify the correction independently",
                     "Someone other than the person who recorded it checks the evidence.")
    if task.status == "verified" and task.effective_at:
        if specified:
            detail = ("The last follow-up is still pending: there is not enough later data to judge."
                      if measured else "Invented later orders stand in for the months after the correction.")
            return _step("followup", "Run the synthetic follow-up", detail, "result")
        return _step("specify", "Set up the measurement",
                     "Lock which deals changed and from when, before seeing any result.", "result")
    if task.status == "failed":
        return _step("redo", "Redo the returned correction",
                     "The reviewer did not accept it. Reopen it, then it needs approval again.")
    return _step("blocked", "The correction task needs attention",
                 "Open it under Action plans. A verified task needs an effective date.", "plans")


def _stages(mode: str, case: dict, task, measured, step: dict) -> list[dict]:
    """The same facts grouped into five stages. A summary for reading, not a second workflow.

    Investigation can stay inconclusive while the case moves on: no rule needs a cause.
    """
    decision = case["approval"]["decision"]
    rejected, approved = decision == "rejected", decision == "approved"
    verified = bool(task and task.status == "verified" and task.effective_at)
    verdicts = {h["verdict"] for h in case["hypotheses"]}
    walking = mode == "walkthrough"

    if rejected:
        correct = "blocked"
    elif verified:
        correct = "done"
    elif not (approved and walking):
        correct = "not_started"
    else:
        correct = "blocked" if task and task.status in {"failed", "blocked", "rejected"} else "active"

    if rejected:
        measure = "blocked"
    elif measured:
        measure = {"improved": "done", "worsened": "done", "pending": "active"}.get(
            measured["verdict"], "inconclusive")
    else:
        measure = "active" if verified and walking else "not_started"

    states = dict(
        detect="done",
        investigate="inconclusive" if "supported" not in verdicts and "inconclusive" in verdicts else "done",
        decide="done" if decision in ("approved", "rejected") else "active" if walking else "not_started",
        correct=correct, measure=measure)
    done = dict(detect=True, investigate=True, decide=decision in ("approved", "rejected"),
                correct=verified, measure=evaluated(measured))
    owner = dict(decide="manager", correct=step["role"] if correct in ("active", "blocked") else None,
                 measure="analyst")
    return [dict(key=key, title=title, state=states[key], done=done[key], role=owner.get(key))
            for key, title in STAGES]


def _record(task, events: list) -> dict:
    """What the correction task has on record, and the attempts a reviewer returned."""
    returned = [dict(by=e["actor"], at=e["at"], reason=e["reason"]) for e in events if e["action"] == "fail"]
    if not task:
        return dict(task=None, returned=returned, rejected=None)
    fields = ("status", "attempt", "criterion", "reporter", "execution_notes", "evidence", "reviewer",
              "review_notes", "verifier", "verification_result", "verification_evidence")
    data = {name: getattr(task, name) for name in fields}
    decision = task.decision.decision if task.decision else ""
    data["approved_by"] = task.decision.by if decision == "approved" else ""
    data["rejected_by"] = task.decision.by if decision == "rejected" else ""
    data["effective_date"] = f"{task.effective_at:%Y-%m-%d}" if task.effective_at else ""
    rejected = next((dict(by=e["actor"], reason=e["reason"]) for e in reversed(events) if e["action"] == "reject"), None)
    return dict(task=data, returned=returned, rejected=rejected if task.status == "rejected" else None)


def build(mode: str, case: dict, confirmed: list[str]) -> dict:
    """Stages, next step, result, personal steps and team activity for one case."""
    source = "walkthrough" if mode == "walkthrough" else "recorded"
    current, events, said = _plans(source, case["case_id"])
    measured = _measured(case, current)
    specified, specs = None, []
    for candidate in current:
        try:
            listed = outcomes.list_outcomes(candidate.id)["specs"]
        except HTTPException:
            continue
        if listed:
            specified, specs = candidate.id, specs + listed
    out = dict(source=source, measured=measured, stages=[], next=None, completed=[], steps=[],
               correction=None, plan_id=None, record=None,
               timeline=team.timeline(mode, case, events, said, specs))
    if case["case_id"] != demo.CASE_ID:
        return out

    plan, task = _correction_task(case, current)
    verified = bool(task and task.status == "verified" and task.effective_at)
    replied = any(h.startswith("reply read") for h in case["history"])
    step = out["next"] = _next(mode, case, task, measured, bool(specified))
    out["stages"] = _stages(mode, case, task, measured, step)
    out["record"] = _record(task, [e for e in events if task and e.get("task_id") == task.id])
    if task and step["key"] in ("submit_task", "approve_task", "record", "verify", "redo", "blocked"):
        step["due"] = task.due_at.isoformat()
    if mode == "walkthrough":
        out["steps"] = _steps(case, task, specified, measured, step["key"])
    out["plan_id"] = specified or (plan.id if verified else None)
    out["completed"] = _completed(case, current, task, specified, measured)
    if replied and confirmed:
        out["correction"] = dict(_template(case, confirmed), deals=confirmed,
                                 plan_id=plan.id if plan else None,
                                 task_id=task.id if task else None,
                                 criterion=task.criterion if task else _template(case, confirmed)["task"]["criterion"])
    return out
