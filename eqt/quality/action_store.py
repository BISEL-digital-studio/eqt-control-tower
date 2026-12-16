"""One immutable row per accepted command. The first row pins the source case."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from eqt import auth
from eqt.config import ROOT
from eqt.quality.actions import ActionPlan, Conflict, FINISHED, apply, new_task
from eqt.quality.case import QualityCase

DDL = """
CREATE TABLE IF NOT EXISTS revisions (
  plan_id TEXT NOT NULL, version INTEGER NOT NULL,
  source TEXT NOT NULL, case_id TEXT NOT NULL, revision TEXT NOT NULL,
  request_id TEXT UNIQUE NOT NULL, request TEXT NOT NULL,
  snapshot TEXT NOT NULL, event TEXT NOT NULL, baseline TEXT,
  PRIMARY KEY(plan_id, version)
)
"""


class MissingPlan(LookupError):
    pass


def path():
    return ROOT / Path(os.getenv("EQT_ACTION_DIR", "data/actions")) / "plans.sqlite3"


@contextmanager
def transaction(write=False):
    db = path()
    if write:
        db.parent.mkdir(exist_ok=True, parents=True)
    if db.is_symlink():
        raise Conflict("Invalid plan database path.")
    # Empty read views need no file or directory on disk.
    empty = not write and not db.exists()
    con = sqlite3.connect(":memory:" if empty else db)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")  # off by default; set outside any transaction
    try:
        with con:
            if write or empty or db.stat().st_size == 0:
                con.execute(DDL)
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield con
    finally:
        con.close()


def latest(con, source, case_id):
    return con.execute("""
        SELECT * FROM revisions WHERE source=? AND case_id=?
        AND (plan_id,version) IN (SELECT plan_id,max(version) FROM revisions GROUP BY plan_id)
        ORDER BY rowid DESC""", (source, case_id)).fetchall()


def history(con, pid):
    rows = con.execute("SELECT event FROM revisions WHERE plan_id=? ORDER BY version", (pid,))
    return [json.loads(row[0]) for row in rows]


def read(con, pid, version=None):
    row = con.execute("""SELECT snapshot FROM revisions WHERE plan_id=?
        AND (? IS NULL OR version=?) ORDER BY version DESC LIMIT 1""", (pid, version, version)).fetchone()
    if not row:
        raise MissingPlan("Unknown plan or revision")
    return ActionPlan.model_validate_json(row[0])


def baseline(con, pid):
    raw = con.execute("SELECT baseline FROM revisions WHERE plan_id=? AND version=1", (pid,)).fetchone()
    return QualityCase.model_validate_json(raw[0])


def check_duplicates(con, plan):
    def keys(p):
        return [(t.title.casefold(), t.owner) for t in p.tasks if t.status not in FINISHED]
    work = keys(plan)
    overlaps = set()
    for row in latest(con, plan.source, plan.case_id):
        if row["plan_id"] != plan.id and row["revision"] == plan.revision:
            overlaps.update(keys(ActionPlan.model_validate_json(row["snapshot"])))
    if len(work) != len(set(work)) or overlaps.intersection(work):
        raise Conflict("An active task already has that title and owner for this case revision.")


# Who may not decide on a task: whoever put it forward, or whoever did the work.
AUTHORED = {"approve": {"create", "add", "edit", "reopen", "submit"},
            "review": {"start", "resume", "report", "evidence"}}
AUTHORED |= {"reject": AUTHORED["approve"], "verify": AUTHORED["review"], "fail": AUTHORED["review"]}


def independent(events, request):
    """Compares account IDs, so a changed name or role does not make someone independent."""
    me, forbidden = auth.current_id(), AUTHORED.get(request.action)
    if me is None or not forbidden:  # None: no signed-in request, as in the command-line tools
        return
    for e in events:
        if e["action"] in forbidden and e.get("task_id") in (None, request.task_id):
            if e.get("actor_id") is None:
                raise Conflict("Part of this task was recorded without a signed-in account, "
                               "so independence cannot be shown.")
            if e["actor_id"] == me:
                raise Conflict("You cannot approve your own submission." if request.action in {"approve", "reject"}
                               else "You cannot verify your own work.")


def save(con, request, case, now, role, pid=None):
    signature = json.dumps([pid, request.model_dump(mode="json")], sort_keys=True)
    previous = con.execute("SELECT * FROM revisions WHERE request_id=?", (request.request_id,)).fetchone()
    if previous:
        if previous["request"] != signature:
            raise Conflict("Request ID was already used with different content.")
        return ActionPlan.model_validate_json(previous["snapshot"])
    if pid is None:
        plan = ActionPlan(**request.plan.model_dump(), id=uuid4().hex, version=1,
                          created_at=now, source=request.source, case_id=case.case_id,
                          revision=request.revision, tasks=[new_task(t, case, now) for t in request.tasks])
        event = dict(action="create", reason=plan.rationale)
    else:
        plan = read(con, pid)
        if plan.version != request.version:
            raise Conflict("Plan changed. Reload before editing.")
        independent(history(con, pid), request)
        apply(plan, request, case, now, role)
        plan.version += 1
        target = plan.tasks[-1].id if request.action == "add" else request.task_id
        task = next((t for t in plan.tasks if t.id == target), None)
        event = dict(action=request.action, task_id=target, reason=request.reason,
                     title=task.title if task else None, attempt=task.attempt if task else None,
                     status=task.status if task else None)
    check_duplicates(con, plan)
    event.update(actor=request.actor, actor_id=auth.current_id(), at=now.isoformat(), version=plan.version, role=role)
    con.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?,?,?,?,?)",
                (plan.id, plan.version, plan.source, plan.case_id, plan.revision,
                 request.request_id, signature, plan.model_dump_json(), json.dumps(event),
                 case.model_dump_json() if pid is None else None))
    return plan
