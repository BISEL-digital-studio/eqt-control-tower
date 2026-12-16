"""Local plans have no transport, model or production execution path."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query

from eqt import auth
from eqt.api import artifacts, health, workspace
from eqt.api.reproduce import confirmed_deals
from eqt.quality import action_store as store
from eqt.quality.action_store import MissingPlan
from eqt.quality.actions import (Command, Conflict, Create, HOURS, Source, TEAMS,
                                 available, interventions, proposal, summary)
from eqt.quality.case import QualityCase

router = APIRouter(prefix="/api/plans")


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def resolve(source, case_id):
    if source == "health":
        mid = case_id.removeprefix("QC-HEALTH-01-")
        health.merchant(mid)
        versions = health.revisions(mid)
        if not versions or versions[-1].case_id != case_id:
            raise HTTPException(404, "Open a health investigation first.")
        case = versions[-1]
        instance = f"health:{len(versions)}"
    else:
        if source == "walkthrough":
            if not workspace.active():
                raise Conflict("This walkthrough ended.")
            marker = workspace.root() / "state" / "instance"
            if not marker.exists():
                raise Conflict("This earlier walkthrough has no instance ID. Planning is unavailable.")
            instance = marker.read_text()
            cases = workspace.cases()
        else:
            cases = artifacts.cases()
            instance = artifacts.load("run.json")["run"]
        row = next((c for c in cases if c["case_id"] == case_id), None)
        if not row:
            raise HTTPException(404, "Unknown source case.")
        case = QualityCase.model_validate(row)
    canonical = json.dumps(case.model_dump(mode="json"), sort_keys=True)
    return case, instance + ":" + hashlib.sha256(canonical.encode()).hexdigest()


@contextmanager
def access(write=False):
    try:
        with workspace.LOCK, health.LOCK, store.transaction(write) as con:
            yield con
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except MissingPlan as exc:
        raise HTTPException(404, "Unknown plan or revision.") from exc
    except sqlite3.Error as exc:
        raise HTTPException(503, "Local plan storage unavailable.") from exc


def permitted(actions):
    """Only what the signed-in person's role may do. The gate enforces it either way."""
    user = auth.current()
    return [a for a in actions if not user or auth.allowed(user["role"], auth.PLAN, a)]


def view(con, plan, revision, current=True):
    stamp = now()
    editable = current and plan.revision == revision
    return dict(plan=plan, summary=summary(plan, stamp), current=editable,
                commands={t.id: permitted(available(t, stamp)) if editable else [] for t in plan.tasks},
                overdue=[t.id for t in plan.tasks if t.due_at < stamp and
                         t.status not in {"verified", "cancelled"}],
                events=[e for e in store.history(con, plan.id) if e["version"] <= plan.version])


@router.get("")
def plans(source: Source, case_id: str):
    with access() as con:
        case, revision = resolve(source, case_id)
        items = [view(con, store.read(con, row["plan_id"]), revision)
                 for row in store.latest(con, source, case_id)]
        remaining = []
        if (case.signal_type == "policy_misconfig" and case.scope.startswith("M-")
                and case.verification.remaining_breaches):
            root = workspace.root() if source == "walkthrough" else artifacts.run_dir()
            ids = case.breach.breaching_ids
            pending = sorted(set(ids) - set(confirmed_deals(root, case.scope, ids)))
            if len(pending) == case.verification.remaining_breaches:
                remaining = pending
        return dict(revision=revision, proposal=proposal(case, now(), remaining), plans=items,
                    teams=TEAMS, hours=HOURS, role=workspace.ROLE, scope=case.scope)


@router.get("/{pid}")
def inspect_plan(pid: str, version: int | None = Query(None, ge=1)):
    with access() as con:
        plan = store.read(con, pid, version)
        try:
            _, revision = resolve(plan.source, plan.case_id)
        except (Conflict, HTTPException):
            revision = None
        return dict(**view(con, plan, revision, version is None), baseline=store.baseline(con, pid),
                    interventions=interventions(plan))


@router.post("")
def create(body: Create):
    with access(write=True) as con:
        case, revision = resolve(body.source, body.case_id)
        if revision != body.revision:
            raise Conflict("Source evidence changed. Reload the case.")
        return store.save(con, body, case, now(), workspace.ROLE)


@router.post("/{pid}/commands")
def command(pid: str, body: Command):
    with access(write=True) as con:
        plan = store.read(con, pid)
        case, revision = resolve(plan.source, plan.case_id)
        if revision != plan.revision:
            raise Conflict("Source revision changed. This plan is historical.")
        return store.save(con, body, case, now(), workspace.ROLE, pid)
