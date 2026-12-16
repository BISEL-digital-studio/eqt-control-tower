"""Working state for open cases: one JSON file under data/state/.

A saved case is never removed, its evidence never changes and its history only
grows. `save` enforces that under a cross-process lock, against what is on disk
at that moment, and publishes the file atomically.
"""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from eqt.config import state_dir
from eqt.quality.case import QualityCase

# What happens to a case after it opens. Everything else describes its evidence.
OPERATIONAL = {"status", "priority", "approval", "verification", "history"}
_THREADS = threading.RLock()
_HELD: set[str] = set()


class StateConflict(RuntimeError):
    """A write that would lose or contradict saved cases. Nothing was changed."""


def path():
    return state_dir() / "state" / "cases.json"


@contextmanager
def locked():
    """One writer at a time across processes. Safe to nest within one thread."""
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    key = str(folder.resolve())
    with _THREADS:
        if key in _HELD:
            yield
            return
        handle = os.open(folder, os.O_RDONLY)  # the directory itself, so no lock file
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
            _HELD.add(key)
            yield
        finally:
            _HELD.discard(key)
            os.close(handle)


def publish(target: Path, text: str) -> None:
    """Readers see the old file or the new one, never part of either."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}-")
    try:
        with os.fdopen(handle, "w") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)


def existing() -> list[QualityCase]:
    """Saved cases, or none. A file that cannot be read is never treated as empty."""
    if not path().exists():
        return []
    try:
        return [QualityCase.model_validate(c) for c in json.loads(path().read_text())]
    except (OSError, ValueError) as exc:
        raise StateConflict(f"{path()} cannot be read, so it is left as it is.") from exc


def evidence(case: QualityCase) -> dict:
    return case.model_dump(mode="json", exclude=OPERATIONAL)


def _keeps(old: QualityCase, new: QualityCase) -> str:
    """Why `new` may not replace `old`, or an empty string."""
    if evidence(new) != evidence(old):
        return "its evidence differs"
    if new.history[:len(old.history)] != old.history:
        return "it changed since it was read, or history would be lost"
    if old.approval.decision in ("approved", "rejected") and new.approval != old.approval:
        return "its recorded decision would change"
    return ""


def save(cases: list[QualityCase]) -> None:
    with locked():
        incoming = {c.case_id: c for c in cases}
        for old in existing():
            why = ("it would be removed" if old.case_id not in incoming
                   else _keeps(old, incoming[old.case_id]))
            if why:
                raise StateConflict(f"Not saved: {old.case_id} {why}. Nothing was changed.")
        publish(path(), json.dumps([c.model_dump(mode="json") for c in cases], indent=1))


def load() -> list[QualityCase]:
    if not path().exists():
        raise SystemExit("No cases yet. Run `python -m eqt.run` first.")
    return [QualityCase.model_validate(c) for c in json.loads(path().read_text())]


def get(cases: list[QualityCase], case_id: str) -> QualityCase:
    for c in cases:
        if c.case_id == case_id:
            return c
    raise SystemExit(f"unknown case {case_id}; see `python -m eqt.case list`")
