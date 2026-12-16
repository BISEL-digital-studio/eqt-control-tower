"""Transactional conversation snapshots alongside CP6 revisions."""
import json

from fastapi import APIRouter, HTTPException, Query

from eqt import demo
from eqt.api import artifacts, health, plans, workspace
from eqt.quality import action_store as store
from eqt.quality.actions import Source
from eqt.quality.operations import Operation, apply, flags, require, thread

router = APIRouter(prefix="/api/operations")
DDL = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT NOT NULL, version INTEGER NOT NULL, revision TEXT NOT NULL,
    request_id TEXT UNIQUE NOT NULL, signature TEXT NOT NULL, snapshot TEXT NOT NULL,
    PRIMARY KEY(id, version), UNIQUE(revision, version)
)
"""


def rows(con):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='conversations'").fetchone():
        return []
    return [json.loads(row[0]) for row in con.execute("""
        SELECT snapshot FROM conversations WHERE (id, version) IN
        (SELECT id, max(version) FROM conversations GROUP BY id) ORDER BY rowid DESC
    """)]


def linked(con, data):
    return [store.read(con, row["plan_id"]) for row in store.latest(con, data["source"], data["case_id"])
            if row["revision"] == data["revision"]]


def case_messages(source, case_id):
    """What was sent and received from the case page, read from the case's own files."""
    if source not in ("walkthrough", "recorded"):
        return []
    root = workspace.root() if source == "walkthrough" else artifacts.run_dir()
    out = [dict(id=path.name, direction="outbound", status="sent from case",
                subject=_header(path, "Subject"), body=path.read_text().partition("\n\n")[2].strip())
           for path in sorted((root / "outbox").glob(f"{case_id}-*.txt"))]
    if case_id == demo.CASE_ID and len(out) and plans.resolve(source, case_id)[0].verification.remaining_breaches is not None:
        text = demo.REPLY.read_text()
        out.insert(1, dict(id="reply", direction="inbound", status="reply read on case",
                           subject="Merchant reply (seeded, simulated)", body=text.strip()))
    return out


def _header(path, name):
    head = path.read_text().partition("\n\n")[0].splitlines()
    return next((line.split(": ", 1)[1] for line in head if line.startswith(name + ": ")), "")


def view(con, data, current):
    work = linked(con, data)
    return dict(**data, current=current, plans=work, flags=flags(data, plans.now().date(), work),
                case_messages=case_messages(data["source"], data["case_id"]) if current else [],
                role=workspace.ROLE)


def load(con, source, case_id):
    case, revision = plans.resolve(source, case_id)
    require(case.scope.startswith("M-"), "Merchant case required.")
    existing = next((d for d in rows(con) if d["revision"] == revision and d["source"] == source
                     and d["case_id"] == case_id), None)
    return case, existing or thread(case, source, revision, health.merchant(case.scope))


@router.get("")
def inbox(source: Source | None = None, case_id: str | None = None):
    with plans.access() as con:
        if source or case_id:
            require(source and case_id, "Provide both source and case_id.")
            return [view(con, load(con, source, case_id)[1], True)]
        results = []
        for data in rows(con):
            try:
                current = plans.resolve(data["source"], data["case_id"])[1] == data["revision"]
            except (HTTPException, plans.Conflict):
                current = False
            results.append(view(con, data, current))
        # A walkthrough's conversation, held on the case page, belongs here too.
        source = "walkthrough"
        listed = any(d["current"] and (d["source"], d["case_id"]) == (source, demo.CASE_ID) for d in results)
        if not listed and workspace.active() and case_messages(source, demo.CASE_ID):
            results.insert(0, view(con, load(con, source, demo.CASE_ID)[1], True))
        return results


@router.get("/{tid}")
def snapshot(tid: str, version: int = Query(ge=1)):
    with plans.access() as con:
        if any(d["id"] == tid for d in rows(con)):
            row = con.execute("SELECT snapshot FROM conversations WHERE id=? AND version=?",
                              (tid, version)).fetchone()
            if row:
                return json.loads(row[0])
        raise HTTPException(404, "Unknown conversation revision.")


@router.post("")
def command(body: Operation):
    with plans.access(write=True) as con:
        case, data = load(con, body.source, body.case_id)
        require(data["revision"] == body.revision, "Source changed. Reload the case.")
        con.execute(DDL)
        signature = body.model_dump_json()
        retry = con.execute("SELECT signature, snapshot FROM conversations WHERE request_id=?",
                            (body.request_id,)).fetchone()
        if retry:
            require(signature == retry["signature"], "Request ID already used.")
            return json.loads(retry["snapshot"])
        require(body.version == data["version"], "Conversation changed. Refresh before editing.")
        apply(data, body, case, linked(con, data), plans.now(), workspace.ROLE)
        con.execute("INSERT INTO conversations VALUES (?,?,?,?,?,?)",
                    (data["id"], data["version"], data["revision"], body.request_id,
                     signature, json.dumps(data)))
        return data
