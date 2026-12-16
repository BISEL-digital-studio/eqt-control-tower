"""API and static interface.  uvicorn eqt.api.main:app

The committed run is never written. Writes are limited to local walkthrough,
health, action, operations, measurement and imported helpdesk records. No message is
sent to anyone; a configured helpdesk connection is only read.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from functools import lru_cache

import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool, field_validator

from eqt import auth
from eqt.agents.llm import ReplayMiss
from eqt.api import (artifacts, casefile, health, integrations, journey, operations, outcomes, overview, plans,
                     team, workspace)
from eqt.config import ROOT
from eqt.gate.approval import ApprovalError
from eqt.xray import install


@asynccontextmanager
async def lifespan(_: FastAPI):
    with workspace.LOCK:
        workspace.isolated()  # refuse to serve with the walkthrough over operational state
    yield


app = FastAPI(title="EQT Control Tower", docs_url=None, redoc_url=None, lifespan=lifespan)


class Simulated(BaseModel):
    simulated: StrictBool

    @field_validator("simulated")
    @classmethod
    def must_be_simulated(cls, value):
        if not value:
            raise ValueError("Simulation acknowledgement required")
        return value


NAME = r"^[^\x00-\x1f]*[^\s\x00-\x1f][^\x00-\x1f]*$"


class Decision(BaseModel):
    approve: StrictBool
    by: str = Field(min_length=1, max_length=60, pattern=NAME)


class Reply(Simulated):
    by: str = Field(default="", max_length=60)  # who pressed the button, for the activity list


class Note(BaseModel):
    by: str = Field(min_length=1, max_length=60, pattern=NAME)
    text: str = Field(min_length=1, max_length=500, pattern=r"\S")
    request_id: str = Field(min_length=1, max_length=64)


def _log(case_id: str, kind: str, actor: str) -> None:
    """The action is already saved; if its time cannot be, the timeline shows none."""
    try:
        team.record(case_id, kind, actor)
    except HTTPException:
        pass


@app.exception_handler(ApprovalError)
def not_allowed(_: Request, exc: ApprovalError):
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.exception_handler(ReplayMiss)
def not_cached(_: Request, exc: ReplayMiss):
    return JSONResponse({"detail": "Replay unavailable. Check the committed cache and dataset."}, status_code=503)


@app.middleware("http")
async def revalidate(request: Request, call_next):
    try:
        response = await call_next(request)
    except (OSError, ValueError, KeyError, IndexError, StopIteration, duckdb.Error):
        response = JSONResponse(
            {"detail": "Local data unavailable or invalid. Check run files and walkthrough state."},
            status_code=503,
        )
    response.headers["Cache-Control"] = "no-cache"  # never serve a stale script
    return response


@lru_cache(maxsize=1)
def _recorded() -> dict:  # artifacts and CSVs do not change while serving
    return overview.build()


def _overview() -> dict:
    with workspace.LOCK:
        if workspace.active():
            data = {**overview.build(workspace.cases(), workspace.root()), "mode": "walkthrough"}
        else:
            data = {**_recorded(), "mode": "recorded"}
        # Measured results are read beside the case, never written into it.
        measured = journey.measured_cases(data["mode"])
        data["queue"] = [{**row, "measured": measured.get(row["case_id"])} for row in data["queue"]]
        checks = data["verification"]
        judged = sum(journey.evaluated(m) for m in measured.values())
        if judged:
            data["verification"] = {**checks, "measured": judged,
                                    "outcome_pending": checks["outcome_pending"] - judged}
        return data


@app.get("/api/overview")
def get_overview() -> dict:
    return _overview()


@app.get("/api/cases")
def get_cases() -> list[dict]:
    return _overview()["queue"]


def _cases():
    with workspace.LOCK:
        return workspace.cases() if workspace.active() else artifacts.cases()


@app.get("/api/cases/{case_id}")
def get_case(case_id: str) -> dict:
    for case in _cases():
        if case["case_id"] == case_id:
            return case
    raise HTTPException(404, "unknown case")


@app.get("/api/cases/{case_id}/file")
def get_case_file(case_id: str) -> dict:
    try:
        return casefile.build(case_id)
    except casefile.UnknownCase:
        raise HTTPException(404, "unknown case")


@app.post("/api/walkthrough")
def start_walkthrough(_: Simulated) -> dict:
    workspace.start()
    return {"mode": "walkthrough"}


@app.delete("/api/walkthrough")
def end_walkthrough() -> dict:
    workspace.discard()
    return {"mode": "recorded"}


@app.post("/api/cases/{case_id}/decision")
def decide(case_id: str, body: Decision) -> dict:
    with workspace.LOCK:
        workspace.decide(case_id, body.approve, body.by.strip())
        _log(case_id, "decision", body.by.strip())
        return casefile.build(case_id)


@app.post("/api/cases/{case_id}/reply")
def load_reply(case_id: str, body: Reply) -> dict:
    with workspace.LOCK:
        workspace.load_reply(case_id)
        _log(case_id, "reply", body.by.strip())
        return casefile.build(case_id)


@app.post("/api/cases/{case_id}/notes")
def add_note(case_id: str, body: Note) -> dict:
    """An internal note for colleagues. It is never sent to a merchant."""
    with workspace.LOCK:
        if not any(c["case_id"] == case_id for c in _cases()):
            raise HTTPException(404, "unknown case")
        team.record(case_id, "note", body.by.strip(), body.text.strip(), body.request_id)
        return casefile.build(case_id)


@app.get("/api/team")
def get_team() -> dict:
    return team.work()


app.add_middleware(auth.Gate)
app.include_router(auth.router)
app.include_router(health.router)
app.include_router(plans.router)
app.include_router(operations.router)
app.include_router(outcomes.router)
app.include_router(integrations.router)
install(app)
app.mount("/", StaticFiles(directory=ROOT / "eqt" / "web", html=True), name="web")
