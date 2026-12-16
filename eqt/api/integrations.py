"""The helpdesk connection: its status, its synchronisations and what they mean for a case.

Zendesk is only read. The one action offered on what was read is a draft task in the
ordinary action plans, which still needs a person to submit and approve it.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from eqt.api import plans, workspace
from eqt.integrations import mapping, store, sync
from eqt.integrations.zendesk import MODES, SCOPE, Client, ZendeskError, config
from eqt.quality import action_store
from eqt.quality.actions import HOURS, Create

router = APIRouter(prefix="/api/integrations/zendesk")
NAME = r"^[^\x00-\x1f]*[^\s\x00-\x1f][^\x00-\x1f]*$"
FOLLOWUP = "Check customer tickets"
TEAM = ("CS Ops", "Content")  # never the team that owns the case's correction


class Actor(BaseModel):
    by: str = Field(min_length=1, max_length=60, pattern=NAME)


class FollowUp(Actor):
    case_id: str = Field(min_length=1, max_length=120)


@contextmanager
def storage(write=False):
    try:
        with store.transaction(write) as con:
            yield con
    except sqlite3.Error as exc:
        raise HTTPException(503, "Local integration storage unavailable.") from exc


def status() -> dict:
    cfg = config()
    account = cfg.account
    records, runs, trail = [], [], []
    if account:
        with storage() as con:
            if con.execute("SELECT 1 FROM sqlite_master WHERE name='audit'").fetchone():
                records, runs, trail = store.current(con, account), store.runs(con, account), store.trail(con, account)
    checked = next((e for e in trail if e["action"] in ("Connection test", "Synchronisation")), None)
    state = ("not_configured" if not cfg.configured else "not_tested" if not checked
             else "connected" if checked["ok"] else "failing")
    mapped = [r for r in records if r["outcome"] == "mapped"]
    return dict(
        configured=cfg.configured, state=state, mode=cfg.mode if cfg.mode in MODES else "",
        subdomain=cfg.subdomain if cfg.configured else "", scope=SCOPE, lookback_days=cfg.lookback_days,
        missing=cfg.missing, problems=cfg.problems, last_check=checked,
        last_sync=next((r for r in runs if r["status"] != "failed"), None),
        tickets=mapped, exceptions=[r for r in records if r["outcome"] in ("unmatched", "rejected")],
        removed=sum(r["outcome"] == "removed" for r in records),
        synthetic=sum(r.get("synthetic", False) for r in mapped), runs=runs, audit=trail)


def client() -> Client:
    try:
        return Client(config())
    except ZendeskError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("")
def get_status() -> dict:
    return status()


@router.post("/test")
def test_connection(body: Actor) -> dict:
    connection = client()
    try:
        result = sync.test(connection, body.by.strip())
    except sqlite3.Error as exc:
        raise HTTPException(503, "Local integration storage unavailable.") from exc
    return dict(result=result, status=status())


@router.post("/sync")
def synchronise(body: Actor) -> dict:
    connection = client()
    try:
        result = sync.run(connection, body.by.strip())
    except sync.Busy as exc:
        raise HTTPException(409, str(exc)) from exc
    except sqlite3.Error as exc:
        raise HTTPException(503, "Local integration storage unavailable.") from exc
    return dict(result=result, status=status())


def _covered(con, account: str, source: str, case_id: str, revision: str) -> dict:
    """Ticket ID to the follow-up task already raised for it, unless that task was cancelled."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='followups'").fetchone():
        return {}
    rows = con.execute("SELECT plan_id, ticket_ids FROM followups WHERE account=? AND source=? "
                       "AND case_id=? AND revision=?", (account, source, case_id, revision)).fetchall()
    out = {}
    with plans.access() as records:
        for row in rows:
            try:
                task = action_store.read(records, row["plan_id"]).tasks[0]
            except action_store.MissingPlan:
                continue
            if task.status != "cancelled":
                out.update({i: task.status for i in json.loads(row["ticket_ids"])})
    return out


def signals(case: dict, confirmed: list[str]) -> dict | None:
    """What the imported tickets add to one merchant case. None where a ticket cannot match."""
    deals = (case.get("action") or {}).get("deal_ids") or []
    if not case["scope"].startswith("M-") or not deals:
        return None
    cfg = config()
    out = dict(configured=cfg.configured, mode=cfg.mode, subdomain=cfg.subdomain, synced_at="", sync_error="",
               deals=[], tickets=[], other=0, to_follow_up=[])
    if not cfg.configured:
        return out
    source = "walkthrough" if workspace.active() else "recorded"
    with storage() as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='audit'").fetchone():
            return out
        records = [r for r in store.current(con, cfg.account) if r["outcome"] == "mapped"]
        runs = store.runs(con, cfg.account)
        with plans.access():
            revision = plans.resolve(source, case["case_id"])[1]
        covered = _covered(con, cfg.account, source, case["case_id"], revision)
    out["synced_at"] = next((r["finished_at"] for r in runs if r["status"] != "failed"), "")
    out["sync_error"] = runs[0]["error"] if runs else ""
    scope = set(deals) | set(case["breach"]["breaching_ids"])
    tickets = [dict(r, followup=covered.get(r["ticket_id"], "")) for r in records if scope & set(r["deal_ids"])]
    out["other"] = sum(r["merchant_id"] == case["scope"] and not scope & set(r["deal_ids"]) for r in records)
    group = lambda d: "flagged" if not confirmed else "reported" if d in confirmed else "held"
    for deal in sorted(scope):
        found = [t for t in tickets if deal in t["deal_ids"]]
        if found:
            out["deals"].append(dict(deal_id=deal, group=group(deal), tickets=len(found),
                                     unsolved=sum(t["status"] in mapping.UNSOLVED for t in found)))
    out["tickets"] = tickets
    out["to_follow_up"] = [t["ticket_id"] for t in tickets
                           if t["status"] in mapping.UNSOLVED and not t["followup"]]
    return out


@router.post("/followup")
def follow_up(body: FollowUp) -> dict:
    """A draft task listing the unsolved tickets. It changes nothing in Zendesk."""
    from eqt.api import casefile  # casefile reads this module

    with workspace.LOCK:
        try:
            view = casefile.build(body.case_id)
        except casefile.UnknownCase:
            raise HTTPException(404, "unknown case")
        found = view["helpdesk"]
        if not found or not found["to_follow_up"]:
            raise HTTPException(409, "There is no unsolved ticket without a follow-up task.")
        chosen = [t for t in found["tickets"] if t["ticket_id"] in found["to_follow_up"]]
        case, account = view["case"], config().account
        source = "walkthrough" if view["mode"] == "walkthrough" else "recorded"
        held = {d["deal_id"] for d in found["deals"] if d["group"] != "reported"}
        priority = "P2" if any(held & set(t["deal_ids"]) for t in chosen) else "P3"
        owner = next(t for t in TEAM if t != case["action"]["owner"])
        numbers = ", ".join(f"#{t['ticket_id']}" for t in chosen)
        listed = "; ".join(f"#{t['ticket_id']} ({', '.join(t['deal_ids'])}, {t['status']}, "
                           f"matched by {', '.join(t['matched_by'])})" for t in chosen[:8])
        more = f"; and {len(chosen) - 8} more" if len(chosen) > 8 else ""
        label = f"Zendesk {config().subdomain} ({config().mode} mode), synced {found['synced_at'][:16]} UTC"
        with plans.access(write=True) as records:
            current, revision = plans.resolve(source, body.case_id)
            stamp = plans.now()
            request = Create(
                source=source, case_id=body.case_id, revision=revision, actor=body.by.strip(),
                request_id=uuid4().hex,
                plan=dict(objective=f"Follow up customer tickets for {case['scope']}"[:120],
                          rationale="Customers have open tickets naming deals in this case. A ticket shows "
                                    "that a customer wrote, not what caused the problem."),
                tasks=[dict(title=f"{FOLLOWUP} {numbers}"[:120], owner=owner, priority=priority,
                            due_at=stamp + timedelta(hours=HOURS[priority]),
                            description=f"{label}: {listed}{more}."[:1500],
                            criterion="Each listed ticket is read in Zendesk and what the customer reports "
                                      "is recorded with its ticket number.")])
            plan = action_store.save(records, request, current, stamp, workspace.ROLE)
            # Written while the plan is still uncommitted: if this fails, neither is kept.
            with storage(write=True) as con:
                store.insert(con, "followups", account=account, source=source, case_id=body.case_id,
                             revision=revision, plan_id=plan.id,
                             ticket_ids=json.dumps([t["ticket_id"] for t in chosen]), at=store.now())
                store.audit(con, account, body.by.strip(), "Follow-up task drafted", True,
                            f"{body.case_id}: tickets {numbers}")
        return casefile.build(body.case_id)
