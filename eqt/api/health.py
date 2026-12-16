"""Local investigative cases, isolated from the recorded and walkthrough stores."""
import json
import os
import re
import threading
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import APIRouter, HTTPException

from eqt.api import artifacts
from eqt.config import ROOT
from eqt.data import connect
from eqt.quality.case import QualityCase
from eqt.quality.health import review_case, snapshot

router = APIRouter(prefix="/api/health")
LOCK = threading.RLock()


@lru_cache(maxsize=1)
def source():
    with connect() as con:
        return snapshot(con)


def directory():
    return ROOT / Path(os.getenv("EQT_HEALTH_DIR", "data/health"))


def merchant(mid):
    item = source()["merchants"].get(mid)
    if item is None or not re.fullmatch(r"M-[0-9A-F]{8}", mid):
        raise HTTPException(404, "Unknown merchant")
    return item


def revisions(mid):
    path = directory() / f"{mid}.json"
    if path.is_symlink():
        raise ValueError("Invalid review path")
    if not path.exists():
        return []
    entries = json.loads(path.read_text())
    if not entries or not isinstance(entries, list):
        raise ValueError("Invalid case history")
    cases = [QualityCase.model_validate(entry) for entry in entries]
    if any(c.scope != mid or c.case_id != f"QC-HEALTH-01-{mid}" for c in cases):
        raise ValueError("Invalid case identity")
    return cases


@router.get("")
def index():
    data = source()
    opened = {p.stem for p in directory().glob("M-*.json")}
    rows = []
    for mid, m in data["merchants"].items():
        rows.append(dict(id=mid, name=m["merchant_name"], status=m["status"], eligible=m["eligible"],
                         score=m["current"]["score"], band=m["current"]["band"],
                         orders=m["current"]["orders"], delta=m["delta"], change=m["change"],
                         opened=mid in opened))
    rows.sort(key=lambda r: (not r["eligible"], r["score"] is None, r["score"], r["id"]))
    return {"rows": rows, **{k: v for k, v in data.items() if k != "merchants"}}


@router.get("/{mid}")
def detail(mid: str):
    item = merchant(mid)
    with LOCK:
        cases = revisions(mid)
    related = [c["case_id"] for c in artifacts.cases() if c["scope"] == mid]
    return {"merchant": item, "cases": cases, "related": related,
            "can_update": item["eligible"] and (not cases or
                cases[-1].evidence.model_dump(mode="json") !=
                review_case(source(), mid).evidence.model_dump(mode="json"))}


@router.post("/{mid}/case")
def open_review(mid: str):
    if not merchant(mid)["eligible"]:
        raise HTTPException(409, "No active merchant review trigger")
    with LOCK:
        state = detail(mid)
        if not state["can_update"]:
            return state
        case = review_case(source(), mid)
        if state["cases"]:
            old = state["cases"][-1]
            if old.status != "open" or old.action or old.approval.required:
                raise HTTPException(409, "Case has actions or decisions. Manual review required.")
            case.history = old.history + case.history
        entries = [c.model_dump(mode="json") for c in [*state["cases"], case]]
        folder = directory()
        folder.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", dir=folder, delete=False) as tmp:
            pending = Path(tmp.name)
            try:
                json.dump(entries, tmp, indent=2)
                tmp.flush()
                os.fsync(tmp.fileno())
                pending.replace(folder / f"{mid}.json")
            finally:
                pending.unlink(missing_ok=True)
        return detail(mid)
