"""A working copy of the merchant walkthrough, kept in data/web/.

Each step calls the same functions as `python -m eqt.demo --replay`. Models are
only replayed from the committed cache, so nothing here can make a live call.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from eqt import case as cli
from eqt import demo, run
from eqt.agents.llm import LLM
from eqt.agents.orchestrator import handle
from eqt.config import ROOT, state_dir
from eqt.data import connect
from eqt.gate.approval import ApprovalError
from eqt.obs.ledger import Ledger
from eqt.quality import store
from eqt.quality.builder import build
from eqt.sentinel import run_all

LOCK = threading.RLock()  # the settings below are process-wide, so one request at a time
ROLE = "ops_lead"  # a role flag, not authentication


def root() -> Path:
    raw = Path(os.environ.get("EQT_WEB_STATE_DIR", "data/web"))
    return raw if raw.is_absolute() else ROOT / raw


@contextmanager
def replaying(directory: Path | None = None):
    """State goes to the workspace; model outputs come from the Gemini cache."""
    wanted = {"EQT_STATE_DIR": str(directory or root())}
    for role in ("ORCHESTRATOR", "SPECIALIST"):
        wanted |= {f"EQT_{role}_PROVIDER": "gemini", f"EQT_{role}_MODEL": ""}
    with LOCK:
        before = {k: os.environ.get(k) for k in wanted}
        os.environ.update(wanted)
        try:
            yield
        finally:
            for k, v in before.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def active() -> bool:
    return (root() / "state" / "cases.json").exists()


def cases() -> list[dict]:
    with replaying():
        saved = store.load()
        if not saved:
            raise ValueError("Empty walkthrough")
        return sorted((c.model_dump(mode="json") for c in saved),
                      key=lambda c: c["priority"])


def _within(path: Path, folder: Path) -> bool:
    """True if `path` is `folder` or lies inside it, under any spelling or link."""
    folder = folder.resolve()

    def same(other: Path) -> bool:
        try:
            return other.samefile(folder)
        except OSError:  # not created yet: compare the resolved names, ignoring case
            return str(other).casefold() == str(folder).casefold()

    resolved = path.resolve()
    return any(same(p) for p in (resolved, *resolved.parents))


def isolated() -> Path:
    """The walkthrough directory, refused if replacing it could touch operational state.

    Call outside `replaying`, which points the state settings at the walkthrough.
    """
    demo_dir = root()
    for operational in (state_dir(), ROOT / "data"):
        held = [operational / name for name in (*cli.RESET_DIRS, "backups")]
        held += [operational / "state" / name for name in ("cases.json", "overlay.json")]
        if _within(operational, demo_dir) or any(
                _within(p, demo_dir) or _within(demo_dir, p) for p in held):
            raise ApprovalError("The walkthrough needs a directory separate from operational state. "
                                "Set EQT_WEB_STATE_DIR to another one.")
    return demo_dir


@contextmanager
def _transaction(*, fresh=False):
    """Prepare a separate copy. Publish only after replay and persistence succeed."""
    with LOCK:
        isolated()
        target = root()
        if target.is_symlink() or target.resolve() in (ROOT, ROOT / "data"):
            raise ApprovalError("Choose a dedicated walkthrough directory.")
        if target.exists():
            allowed = {"state/instance", "state/cases.json", "state/overlay.json", f"memory/{demo.REPLY.stem}.md",
                       f"outbox/{demo.CASE_ID}-01.txt", f"outbox/{demo.CASE_ID}-02.txt"}
            for path in target.rglob("*"):
                names = cli.RESET_DIRS if path.is_dir() else allowed
                if path.is_symlink() or str(path.relative_to(target)) not in names:
                    raise ApprovalError("Unexpected walkthrough files. Use a new directory.")
            if any(target.iterdir()) and not active():
                raise ApprovalError("Walkthrough state is incomplete. Use a new directory.")
            # Only a walkthrough writes this mark. Cases without it belong to someone else.
            if active() and not (target / "state" / "instance").is_file():
                raise ApprovalError("This directory holds cases no walkthrough created. "
                                    "Set EQT_WEB_STATE_DIR to another one.")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".eqt-next-") as tmp:
            candidate = Path(tmp) / "web"
            if target.exists() and not fresh:
                shutil.copytree(target, candidate)
            with replaying(candidate):
                yield
            # A failed rename must never remove the previous state during cleanup.
            previous = None
            if target.exists():
                previous = Path(tempfile.mkdtemp(dir=target.parent, prefix=".eqt-old-"))
                target.rename(previous / "web")
            try:
                if candidate.exists():
                    candidate.rename(target)
            except OSError:
                if previous:
                    (previous / "web").rename(target)
                raise
            if previous:
                shutil.rmtree(previous, ignore_errors=True)


def start() -> None:
    with _transaction(fresh=True), connect() as con:
        chosen = run.select(run_all(con), 2)
        llm = LLM(Ledger(), replay=True)
        findings = [handle(con, s, llm) for s in chosen]
        cases = build(con, chosen, findings)
        if not any(c.case_id == demo.CASE_ID for c in cases):
            raise ApprovalError("Seeded merchant missing from this dataset.")
        store.save(cases)
        (state_dir() / "state" / "instance").write_text(uuid4().hex)


def discard() -> None:
    with _transaction(fresh=True):
        pass


@contextmanager
def _step(case_id: str):
    with LOCK:
        if not active():
            raise ApprovalError("No walkthrough is running. Start one first.")
        if case_id != demo.CASE_ID:
            raise ApprovalError(f"The walkthrough covers {demo.CASE_ID} only.")
        with _transaction():
            all_cases = store.load()
            case = next((c for c in all_cases if c.case_id == case_id), None)
            if case is None:
                raise ApprovalError("Seeded case missing. Restart the walkthrough.")
            yield case
            store.save(all_cases)


def decide(case_id: str, approve: bool, by: str) -> None:
    with _step(case_id) as case:
        cli.approve(case, by, ROLE, approve)


def load_reply(case_id: str) -> None:
    """Read the seeded reply. Correction, re-check and follow-up happen with no further step."""
    with _step(case_id) as case:
        if case.status != "awaiting_reply":
            raise ApprovalError("The reply can be loaded once, after the first email is sent.")
        with connect() as con:
            cli.reply(con, LLM(Ledger(), replay=True), case, demo.REPLY.read_text())
