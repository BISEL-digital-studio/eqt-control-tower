"""What replay and reset may do to saved operational state: add to it, never remove."""
from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from eqt.config import state_dir
from eqt.quality import overlay, store
from eqt.quality.case import QualityCase

FLAG = "--replace-state"  # an additive refresh. It never replaces or removes a saved case.
DIRS = ("state", "outbox", "memory")


def refuse_walkthrough() -> None:
    """A web walkthrough's directory is replaced on reset, so nothing else may live there."""
    if (state_dir() / "state" / "instance").exists():
        raise store.StateConflict(
            f"Refused: {state_dir()} is a web walkthrough directory and is cleared on reset. "
            "Set EQT_STATE_DIR to another one. Nothing was changed.")


def acted_on(case: QualityCase) -> bool:
    return (case.approval.decision in ("approved", "rejected")
            or case.verification.configuration != "not_run"
            or any(not line.startswith("opened:") for line in case.history))


def refuse_early(authorised: bool) -> None:
    """Before any work: a fresh run can never equal a case somebody has acted on."""
    held = [c for c in store.existing() if acted_on(c)]
    if held and not authorised:
        raise store.StateConflict(_refusal([f"{c.case_id}: {c.status}" for c in held]))


def _refusal(held: list[str]) -> str:
    return ("eqt.run refused: saved cases would change in "
            f"{state_dir()}\n" + "".join(f"  - {line}\n" for line in held)
            + f"Nothing was changed. {FLAG} adds new cases and keeps every saved one.")


def publish(incoming: list[QualityCase], authorised: bool) -> list[str]:
    """Save a run's cases. Returns the IDs added. Decided under the state lock."""
    with store.locked():
        saved = store.existing()
        if not saved:
            store.save(incoming)
            return [c.case_id for c in incoming]
        if [c.model_dump() for c in saved] == [c.model_dump() for c in incoming]:
            return []
        if not authorised:
            raise store.StateConflict(_refusal([f"{c.case_id}: {c.status}" for c in saved]))
        known = {c.case_id: c for c in saved}
        clash = [c.case_id for c in incoming
                 if c.case_id in known and store.evidence(c) != store.evidence(known[c.case_id])]
        if clash:
            raise store.StateConflict(
                "Refresh refused: the incoming evidence differs from the saved case for "
                f"{', '.join(clash)}. A decision is not carried to different evidence. "
                "Nothing was changed.")
        rank = max(c.priority for c in saved)
        added = [c.model_copy(update={"priority": rank + n})
                 for n, c in enumerate((c for c in incoming if c.case_id not in known), 1)]
        if added:
            backup()
            store.save(saved + added)
        return [c.case_id for c in added]


def history() -> list[str]:
    """Everything a reset would delete that records a case or something someone did."""
    found = [f"{c.case_id}: {c.status}" for c in store.existing()]
    if overlay.path().exists() and overlay.path().read_text().strip() not in ("", "[]"):
        found.append("applied corrections in overlay.json")
    for name, label in (("outbox", "sent messages"), ("memory", "merchant memory")):
        if any(p.is_file() for p in (state_dir() / name).rglob("*")):
            found.append(f"{label} in {name}/")
    return found


def backup() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = state_dir() / "backups" / f"{stamp}-{uuid4().hex[:6]}"
    target.mkdir(parents=True)
    for name in DIRS:
        if (state_dir() / name).exists():
            shutil.copytree(state_dir() / name, target / name)
    print(f"Backup of the previous state: {target}")
    return target
