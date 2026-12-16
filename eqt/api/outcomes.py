"""Outcome measurement for verified Final Sale corrections. Read-only towards cases and data."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import Field

from eqt.api import artifacts, plans, workspace
from eqt.api.reproduce import confirmed_deals
from eqt.config import dataset_dir
from eqt.data import snapshots
from eqt.quality import action_store, outcome_store as store, outcomes
from eqt.quality.actions import Conflict, Request, Short, Text

router = APIRouter()
# The only execution mode CP6 supports. Provenance follows from it and is never chosen.
PROVENANCE = {"local_simulation": "simulated"}


class NewSpec(Request):
    plan_id: Short
    task_id: Short
    attempt: int = Field(strict=True, ge=1)
    case_revision: Short
    target_deal_ids: list[Short] = Field(min_length=1, max_length=100)
    effective_date: date
    effective_provenance: Literal["simulated", "recorded"] | None = None
    followup_days: int = Field(default=90, strict=True, ge=30, le=365)
    # The operator's declaration of what changed. It is attested, not verified.
    change: Literal["final_sale_policy_correction"]
    new_policy: Literal["refundable", "partial_refund", "bucks_only"]
    changed_deal_ids: list[Short] = Field(min_length=1, max_length=100)
    change_description: Text


class Evaluate(Request):
    snapshot_id: Short


class Followup(Request):
    scenario: Literal["improved", "unchanged", "worsened"]


@contextmanager
def access(write=False):
    """The plan locks and transaction, plus the errors particular to measurement."""
    try:
        with plans.access(write) as con:
            yield con
    except store.Missing as exc:
        raise HTTPException(404, str(exc)) from exc
    except snapshots.SnapshotError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(409, "Snapshot files are unavailable.") from exc


def eligible(plan) -> str:
    """Why this plan cannot be measured, or an empty string."""
    if plan.source not in ("recorded", "walkthrough") or not plan.case_id.startswith("QC-CATALOG-01-M-"):
        return "Outcome measurement covers merchant Final Sale cases only."
    return ""


def confirmed(source: str, case) -> list[str] | None:
    """Deals the merchant's reply confirmed, or None when no reply was processed."""
    if case.verification.remaining_breaches is None:
        return None
    root = workspace.root() if source == "walkthrough" else artifacts.run_dir()
    return confirmed_deals(root, case.scope, case.breach.breaching_ids)


def source_case(plan):
    """The case and revision as they are now, or (None, None) when the source no longer has it."""
    try:
        return plans.resolve(plan.source, plan.case_id)
    except (HTTPException, Conflict, KeyError, OSError, ValueError):
        return None, None


def current_case(plan):
    reason = eligible(plan)
    if reason:
        raise Conflict(reason)
    case, revision = plans.resolve(plan.source, plan.case_id)
    if revision != plan.revision:
        raise Conflict("Source revision changed. This plan is historical.")
    return case


def verified_task(plan, task_id, attempt):
    task = next((t for t in plan.tasks if t.id == task_id), None)
    if not task or task.status != "verified" or task.attempt != attempt:
        raise Conflict("Measurement needs this task attempt to be verified.")
    return task


def effective_on(task) -> date | None:
    return task.effective_at.astimezone(timezone.utc).date() if task.effective_at else None


def unsuitable(case, task) -> str:
    """Why a verified task cannot anchor a measurement, or an empty string."""
    if task.execution_mode not in PROVENANCE:
        return "This task's execution mode cannot be measured."
    if not case.action or not case.action.new_policy:
        return "The case records no corrective policy, so no correction can be recognised."
    if task.owner != case.action.owner:
        return (f"Only a verified {case.action.owner} correction task can anchor a measurement, "
                f"not {task.owner} work.")
    if not task.effective_at:
        return "The work report records no effective time."
    return ""


def overlaps(a: dict, b: dict) -> list[str]:
    return sorted(set(a["target_deal_ids"]) & set(b["target_deal_ids"]))


def same_intervention(existing: list[dict], record: dict) -> str | None:
    """A repeat of an earlier intervention, whatever plan or task now describes it."""
    for spec in existing:
        # Version 1 declared nothing and could only measure this correction, so
        # the case, date and deals are enough to identify it.
        legacy = spec.get("protocol_version") == outcomes.LEGACY_PROTOCOL
        declared = legacy or all(spec["declaration"][k] == record["declaration"][k]
                                 for k in ("change", "new_policy"))
        if (declared and spec["case_id"] == record["case_id"]
                and spec["effective_date"] == record["effective_date"] and overlaps(spec, record)):
            return spec["intervention_id"]
    return None


def public(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != "path"}


@router.get("/api/snapshots")
def list_snapshots():
    with access() as con:
        return [public(s) for s in store.snapshots(con)]


def summary(spec: dict, measurements: list[dict], relation: str, shared: list[str]) -> dict:
    """One earlier or later evaluation that touches the same deals."""
    return dict(
        spec_id=spec["id"], plan_id=spec["plan_id"], relation=relation, shared_deal_ids=shared,
        protocol=spec["protocol_version"], intervention_id=spec["intervention_id"],
        effective_date=spec["effective_date"], followup_days=spec["followup_days"],
        created_at=spec["created_at"],
        verdicts=[dict(verdict=m["result"]["verdict"], observed_on=m.get("observed_on"),
                       as_of=m["as_of"], evaluated_at=m["evaluated_at"]) for m in measurements])


@router.get("/api/outcomes")
def list_outcomes(plan_id: str):
    with access() as con:
        plan = action_store.read(con, plan_id)
        reason = eligible(plan)
        base = dict(plan_id=plan.id, eligible=not reason, reason=reason, source_status="current",
                    source=plan.source, expected_policy="", tasks=[], deals=[], specs=[],
                    defaults=dict(followup_days=90, minimum_sample=outcomes.MIN_SAMPLE),
                    labels=dict(synthetic=outcomes.SYNTHETIC_LABEL,
                                attestation=outcomes.ATTESTATION_LABEL))
        if reason:
            return base
        case, revision = source_case(plan)
        live = revision == plan.revision
        base["source_status"] = "current" if live else "source_changed"
        base["case_revision"] = plan.revision
        if case and live:
            replied = confirmed(plan.source, case)
            base["expected_policy"] = case.action.new_policy if case.action else ""
            base["tasks"] = [dict(id=t.id, attempt=t.attempt, title=t.title, owner=t.owner,
                                  effective_date=effective_on(t), problem=unsuitable(case, t))
                             for t in plan.tasks if t.status == "verified"]
            changed = set(case.action.deal_ids) if case.action else set()
            base["deals"] = [dict(id=d, selectable=d in changed and (replied is None or d in replied))
                             for d in case.breach.breaching_ids]

        everything = [(s, store.measurements(con, s["id"])) for s in store.specs(con)]
        for spec, results in everything:
            if spec["plan_id"] != plan.id:
                continue
            legacy = spec["protocol_version"] != outcomes.PROTOCOL
            related, peers = [], []
            for other, theirs in everything:
                shared = overlaps(spec, other)
                if other["id"] == spec["id"] or not shared:
                    continue
                same = other["intervention_id"] == spec["intervention_id"]
                related.append(summary(other, theirs,
                                       "same_intervention" if same else "overlapping_deals", shared))
                peers += theirs if same else []
            attempt_ok = any(t.id == spec["task_id"] and t.attempt == spec["attempt"]
                             and t.status == "verified" for t in plan.tasks)
            status = ("source_changed" if not live or spec["case_revision"] != revision
                      else "current" if attempt_ok else "superseded_attempt")
            if legacy:  # v1 kept no lineage, so only a lone result can be put forward
                verdicts = {m["result"]["verdict"] for m in results}
                lone = results[0] if len(results) == 1 else None
                contradicted = "improved" in verdicts and any(
                    p["result"]["verdict"] in outcomes.UNFAVOURABLE for p in peers)
                if contradicted or (not lone and len(verdicts) > 1):
                    head = dict(state="conflicting", verdict=None, measurement_id=None)
                elif lone:
                    head = dict(state="single", verdict=lone["result"]["verdict"],
                                measurement_id=lone["id"])
                else:
                    head = dict(state="indeterminate" if results else "none",
                                verdict=None, measurement_id=None)
            else:
                head = outcomes.headline(results, peers)
            base["specs"].append(dict(
                spec=spec, legacy=legacy, status=status, measurements=results, headline=head,
                pending=None if results else outcomes.pending(spec), related=related,
                synthetic=(spec["effective_provenance"] == "simulated"
                           or any(m["origin"] == "synthetic" for m in results))))
        return base


@router.post("/api/outcomes/specs")
def create_spec(body: NewSpec):
    signature = body.model_dump_json()
    with access(write=True) as con:
        saved = store.retry(con, store.SPECS, body.request_id, signature)
        if saved:
            return saved
        plan = action_store.read(con, body.plan_id)
        case = current_case(plan)
        if body.case_revision != plan.revision:
            raise Conflict("Source evidence changed. Reload the case.")
        task = verified_task(plan, body.task_id, body.attempt)
        if body.effective_provenance == "recorded":
            raise Conflict("A recorded effective date is not supported. Every CP6 task is a local "
                           "simulation, so provenance is simulated.")
        problem = unsuitable(case, task)
        if problem:
            raise Conflict(problem)
        if body.effective_date != effective_on(task):
            raise Conflict(f"The work report records {effective_on(task)} (UTC) as the effective date.")
        if body.new_policy != case.action.new_policy:
            raise Conflict(f"The approved correction for this case is {case.action.new_policy}.")

        targets = sorted(set(body.target_deal_ids))
        if len(targets) != len(body.target_deal_ids):
            raise Conflict("List each target deal once.")
        if sorted(body.changed_deal_ids) != targets:
            raise Conflict("The declared changed deals must be exactly the deals being measured.")
        if not set(targets) <= set(case.breach.breaching_ids) & set(case.action.deal_ids):
            raise Conflict("Targets must be breaching deals covered by this case's correction.")
        replied = confirmed(plan.source, case)
        if replied is not None and not set(targets) <= set(replied):
            raise Conflict("Deals the merchant held back cannot be measured as corrected.")

        original = snapshots.resolve_path(dataset_dir())
        data = snapshots.load(original)
        baseline = snapshots.manifest(original, snapshots.latest_date(data), "original", body.actor)
        store.register(con, baseline)
        fixed = outcomes.baseline_plan(data, case.breach.breaching_ids, targets,
                                       body.effective_date, body.followup_days)
        record = dict(
            id=uuid4().hex, plan_id=plan.id, task_id=body.task_id, attempt=body.attempt,
            case_id=plan.case_id, case_revision=plan.revision,
            baseline_snapshot_id=baseline["id"], target_deal_ids=targets,
            effective_date=body.effective_date.isoformat(),
            effective_provenance=PROVENANCE[task.execution_mode],
            execution_mode=task.execution_mode, followup_days=body.followup_days,
            minimum_sample=outcomes.MIN_SAMPLE, protocol_version=outcomes.PROTOCOL,
            declaration=dict(change=body.change, new_policy=body.new_policy,
                             changed_deal_ids=targets, description=body.change_description,
                             declared_by=body.actor, label=outcomes.ATTESTATION_LABEL),
            label=outcomes.SYNTHETIC_LABEL, temporal=snapshots.temporal(data),
            created_by=body.actor, created_at=plans.now().isoformat(), **fixed)

        earlier = store.specs(con)
        repeated = same_intervention(earlier, record)
        record["intervention_id"] = repeated or uuid4().hex
        record["repeats_intervention"] = bool(repeated)
        # Any earlier result on any of these deals, whatever plan, task or revision produced it.
        record["after_results"] = any(store.measurements(con, s["id"])
                                      for s in earlier if overlaps(s, record))
        store.add_spec(con, record, body.request_id, signature)
        return record


@router.post("/api/outcomes/{spec}/evaluate")
def evaluate(spec: str, body: Evaluate):
    signature = f"{spec}:{body.model_dump_json()}"
    with access(write=True) as con:
        saved = store.retry(con, store.MEASUREMENTS, body.request_id, signature)
        if saved:
            return saved
        locked = store.spec(con, spec)
        if locked["protocol_version"] != outcomes.PROTOCOL:
            raise Conflict("This specification uses the earlier method. It stays readable. "
                           "Register a new specification to evaluate again.")
        plan = action_store.read(con, locked["plan_id"])
        current_case(plan)
        if locked["case_revision"] != plan.revision:
            raise Conflict("Source revision changed. Register a new specification.")
        verified_task(plan, locked["task_id"], locked["attempt"])

        follow = store.snapshot(con, body.snapshot_id)
        if follow["id"] == locked["baseline_snapshot_id"]:
            raise Conflict("The baseline snapshot holds no follow-up outcome.")
        if follow["origin"] != "synthetic":
            raise Conflict("A simulated intervention can only be measured on synthetic data.")
        original = snapshots.resolve_path(dataset_dir())
        if snapshots.digest(original) != locked["baseline_snapshot_id"]:
            raise Conflict("The original dataset changed since this specification was locked.")
        as_of = date.fromisoformat(follow["as_of"])
        path = snapshots.resolve_path(follow["path"])
        data = snapshots.validate(path, as_of, follow["id"])
        stated = snapshots.declaration(path)
        baseline = snapshots.load(original, locked["baseline_snapshot_id"])
        record = dict(
            id=uuid4().hex, spec_id=spec, snapshot_id=follow["id"], as_of=follow["as_of"],
            origin=follow["origin"], protocol_version=outcomes.PROTOCOL,
            observed_on=stated["observed_on"] if stated else None, completeness=stated,
            snapshot_registered_at=follow["registered_at"],
            ancestors=snapshots.lineage(follow, store.snapshots(con)),
            provenance=dict(data="synthetic", intervention=locked["effective_provenance"]),
            label=outcomes.SYNTHETIC_LABEL,
            registered_before_specification=follow["registered_at"] < locked["created_at"],
            evaluated_by=body.actor, evaluated_at=plans.now().isoformat(),
            result=outcomes.measure(baseline, data, locked, as_of, stated))
        store.add_measurement(con, record, body.request_id, signature)
        return record


def _demo_followup(scenario: str, actor: str) -> str:
    """Generate and register invented follow-up data. The server chooses the folder."""
    from scripts.make_followup_snapshot import AS_OF, build

    folder = action_store.path().parent / "snapshots" / scenario
    with workspace.LOCK:
        if not folder.exists():
            folder.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=folder.parent) as tmp:
                build(scenario, Path(tmp) / scenario)
                (Path(tmp) / scenario).rename(folder)
        row = snapshots.manifest(folder, AS_OF[scenario], "synthetic", actor)
        with access(write=True) as con:
            known = next((s for s in store.snapshots(con) if s["id"] == row["id"]), None)
            if not known:
                store.register(con, row)
    return row["id"]


@router.post("/api/outcomes/{spec}/followup")
def followup(spec: str, body: Followup):
    """Walkthrough only: stand in for the months after a correction with synthetic orders."""
    with access() as con:
        locked = store.spec(con, spec)
        plan = action_store.read(con, locked["plan_id"])
        if plan.source != "walkthrough":
            raise Conflict("Synthetic follow-up data can be generated for a walkthrough only.")
        current_case(plan)
        if locked["effective_date"] != outcomes.SIMULATED_EFFECTIVE.isoformat():
            raise Conflict("The synthetic follow-up assumes a correction effective "
                           f"{outcomes.SIMULATED_EFFECTIVE.isoformat()}.")
    try:
        snapshot_id = _demo_followup(body.scenario, body.actor)
    except snapshots.SnapshotError as exc:
        raise HTTPException(409, str(exc)) from exc
    return evaluate(spec, Evaluate(snapshot_id=snapshot_id, actor=body.actor,
                                   request_id=body.request_id))
