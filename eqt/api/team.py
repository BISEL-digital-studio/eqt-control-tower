"""Who did what on a case, and what is waiting for whom.

Nothing here decides anything. The timeline and the work list are read from the
case, its plans, its conversation and its measurements. The one thing stored here
is what those do not keep: when a case-page action happened, and internal notes.
"""
from __future__ import annotations

import re
from uuid import uuid4

from fastapi import HTTPException

from eqt import demo
from eqt.api import artifacts, plans, workspace
from eqt.quality import action_store
from eqt.quality.actions import FINISHED, Conflict

# Append-only: rows are added, never changed or removed. A restart gets a new instance ID.
DDL = """
CREATE TABLE IF NOT EXISTS activity (
    seq INTEGER PRIMARY KEY, instance TEXT NOT NULL, case_id TEXT NOT NULL, kind TEXT NOT NULL,
    actor TEXT NOT NULL, at TEXT NOT NULL, text TEXT NOT NULL, request_id TEXT UNIQUE NOT NULL
)
"""
# The simulated people. Display only: the server does not authenticate anyone.
ROLES = {"Operations Manager": "manager", "Quality Analyst": "analyst", "Quality Reviewer": "reviewer",
         "Independent Reviewer": "reviewer", "Quality Operator": "operator", "Administrator": "admin"}
NAMES = {"dana": "manager", "alex": "analyst", "rita": "reviewer"}
TASK_ROLE = {"draft": "analyst", "reopened": "analyst", "pending_approval": "manager",
             "approved": "analyst", "in_progress": "analyst", "blocked": "analyst",
             "reported": "analyst", "failed": "analyst", "rejected": "analyst",
             "submitted": "reviewer", "reviewed": "reviewer"}
TASK_VERB = {"draft": "Submit", "reopened": "Resubmit", "pending_approval": "Approve", "approved": "Start",
             "in_progress": "Report on", "blocked": "Unblock", "reported": "Add evidence to",
             "failed": "Redo", "rejected": "Revise", "submitted": "Verify", "reviewed": "Verify"}
# Plan commands worth telling the team about, and whether their reason says something.
PLAN_WORDS = {"approve": ("Approved the correction task", False), "reject": ("Rejected the task", True),
              "report": ("Recorded the correction", True), "evidence": ("Added evidence", True),
              "verify": ("Verified the correction", True), "fail": ("Returned the correction", True),
              "reopen": ("Reopened the task", True), "block": ("Marked the task blocked", True),
              "resume": ("Resumed the task", True), "escalate": ("Escalated the task", True),
              "cancel": ("Cancelled the task", True)}


def _instance() -> str:
    marker = workspace.root() / "state" / "instance"
    return marker.read_text() if workspace.active() and marker.is_file() else ""


def record(case_id: str, kind: str, actor: str, text: str = "", request_id: str = "") -> None:
    with plans.access(write=True) as con:
        instance = _instance()
        if not instance:
            raise Conflict("Notes and activity belong to a walkthrough. Start one first.")
        con.execute(DDL)
        con.execute("INSERT OR IGNORE INTO activity(instance, case_id, kind, actor, at, text, request_id) "
                    "VALUES (?,?,?,?,?,?,?)", (instance, case_id, kind, actor, plans.now().isoformat(),
                                              text, request_id or uuid4().hex))


def stored(case_id: str) -> list[dict]:
    try:
        with plans.access() as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE name='activity'").fetchone():
                return []
            return [dict(row) for row in con.execute(
                "SELECT kind, actor, at, text FROM activity WHERE instance=? AND case_id=? ORDER BY seq",
                (_instance(), case_id))]
    except HTTPException:
        return []


def _entry(actor: str, did: str, result: str = "", at: str = "", kind: str = "action") -> dict:
    named = re.fullmatch(r"(.+) \((.+)\)", actor)
    name, title = named.groups() if named else (actor, "")
    return dict(kind=kind, who=name, title=title, role=ROLES.get(title, ""), at=at, did=did,
                result=result, mentions=[])


def timeline(mode: str, case: dict, plan_events: list, talk_events: list, specs: list) -> list[dict]:
    """In the order things happened. A time is shown only where one was saved."""
    saved = stored(case["case_id"]) if mode == "walkthrough" else []
    first = {}
    for row in saved:
        first.setdefault(row["kind"], row)
    opened = _entry("EQT", "Detected the issue", case["title"] + ".", kind="system")
    out = [opened]
    approval = case["approval"]
    if approval["decision"] in ("approved", "rejected"):
        did = "Approved the correction" if approval["decision"] == "approved" else "Rejected the action"
        out.append(_entry(approval["by"], did,
                          "The first email went to the local outbox." if approval["decision"] == "approved"
                          else "Nothing was sent.", first.get("decision", {}).get("at", "")))
    if any(h.startswith("reply read") for h in case["history"]):
        total = len(case["breach"]["breaching_ids"])
        left = case["verification"]["remaining_breaches"]
        row = first.get("reply", {})
        out.append(_entry(row.get("actor") or "EQT", "Processed the merchant's reply",
                          f"{total - left} deals reported corrected, {left} still open. "
                          "A follow-up email went to the local outbox.", row.get("at", "")))
    later = []
    for e in plan_events:
        if e["action"] in PLAN_WORDS:
            did, speaks = PLAN_WORDS[e["action"]]
            if (e.get("title") or "").startswith("Check customer tickets"):  # not the correction
                did = did.replace("the correction task", "the ticket follow-up") \
                    .replace("the correction", "the ticket follow-up").replace("the task", "the ticket follow-up")
            later.append(_entry(e["actor"], did, e["reason"] if speaks else "", e["at"]))
    later += [_entry(e["actor"], f"Merchant Operations: {e['action']}", e["reason"], e["at"])
              for e in talk_events]
    for item in specs:
        spec = item["spec"]
        later.append(_entry(spec.get("created_by", "EQT"), "Set up the measurement",
                            "What will be measured is locked.", spec["created_at"]))
        later += [_entry(m.get("evaluated_by", "EQT"),
                         "Ran the synthetic follow-up" if item["synthetic"] else "Evaluated a follow-up",
                         "", m.get("evaluated_at", "")) for m in item["measurements"]]
    for row in saved:
        if row["kind"] == "note":
            note = _entry(row["actor"], "Internal note", row["text"], row["at"], "note")
            note["mentions"] = sorted({NAMES[n.lower()] for n in re.findall(r"@(\w+)", row["text"])
                                       if n.lower() in NAMES})
            later.append(note)
    return out + sorted(later, key=lambda x: x["at"])


def _item(role: str, case_id: str, title: str, detail: str = "", due: str = "",
          here: bool = True, href: str = "", kind: str = "task") -> dict:
    return dict(role=role, case_id=case_id, title=title, detail=detail, due=due, here=here,
                href=href or f"#/case/{case_id}", kind=kind)


def work() -> dict:
    """Everything waiting for a simulated person, from the current records."""
    from eqt.api import casefile, operations  # casefile reads this module

    with workspace.LOCK:
        walking = workspace.active()
        source = "walkthrough" if walking else "recorded"
        cases = workspace.cases() if walking else artifacts.cases()
        out, covered = [], None
        if walking and any(c["case_id"] == demo.CASE_ID for c in cases):
            story = casefile.build(demo.CASE_ID)["journey"]
            step = story["next"]
            covered = (story["correction"] or {}).get("task_id")
            if step["role"]:
                out.append(_item(step["role"], demo.CASE_ID, step["title"], step["detail"], step["due"]))
        for case in cases:
            if case["status"] == "awaiting_approval" and not (walking and case["case_id"] == demo.CASE_ID):
                out.append(_item("manager", case["case_id"], "Decide on the recommended action",
                                 case["title"], here=False, kind="decision"))
        with plans.access() as con:
            pairs = [tuple(r) for r in con.execute(
                "SELECT DISTINCT source, case_id FROM revisions WHERE source IN (?, 'health')", (source,))]
            for kind, case_id in pairs:
                try:
                    revision = plans.resolve(kind, case_id)[1]
                except (HTTPException, Conflict):
                    continue
                href = f"#/health/{case_id.removeprefix('QC-HEALTH-01-')}" if kind == "health" else ""
                for row in action_store.latest(con, kind, case_id):
                    if row["revision"] != revision:
                        continue
                    for task in action_store.read(con, row["plan_id"]).tasks:
                        if task.status not in FINISHED and task.id != covered:
                            out.append(_item(TASK_ROLE[task.status], case_id,
                                             f"{TASK_VERB[task.status]}: {task.title}",
                                             f"Action plan task for {task.owner}.",
                                             task.due_at.isoformat(), href=href))
            for talk in operations.rows(con):
                if talk["source"] == source:
                    out += [_item("manager", talk["case_id"], "Review an escalation", e["reason"],
                                  href="#/operations", kind="escalation")
                            for e in talk["escalations"] if e["status"] == "pending review"]
    return dict(mode=source, items=out)
