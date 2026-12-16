"""Operate on cases by hand.

python -m eqt.case list | show ID | approve ID --by NAME | reject ID --by NAME
python -m eqt.case reply ID --file PATH [--replay]
python -m eqt.case reset     removes empty working state. Refused, with no
                             override, while cases or history exist
"""
from __future__ import annotations

import argparse
import shutil
from contextlib import nullcontext
from pathlib import Path

from eqt.agents.llm import LLM
from eqt.config import state_dir
from eqt.data import connect
from eqt.gate import approval
from eqt.obs.ledger import Ledger
from eqt.quality import guard, loop, overlay, store

RESET_DIRS = guard.DIRS


def reset() -> list[str]:
    """Delete working state that holds no case and no history. Never dataset/, runs/ or cache."""
    gone = []
    with store.locked():
        held = guard.history()
        if held:
            raise store.StateConflict(
                f"eqt.case reset refused: it would destroy operational history in {state_dir()}\n"
                + "".join(f"  - {line}\n" for line in held)
                + "Nothing was changed. To rehearse, set EQT_STATE_DIR to a new directory.")
        for name in RESET_DIRS:
            folder = state_dir() / name
            if folder.exists():
                shutil.rmtree(folder)
                gone.append(str(folder))
    return gone


def approve(case, by: str, role: str, ok: bool = True) -> str | None:
    approval.decide(case, ok, by, role)
    if ok and case.draft and case.approval.deal_ids:
        return loop.send(case, case.draft, case.approval.deal_ids)
    return None


def reply(con, llm: LLM, case, text: str) -> str | None:
    """Everything a reply triggers. No human step: it stays inside the approval."""
    overlay.apply(con)
    reading = loop.ingest_reply(con, llm, case, text)
    return loop.follow_up(con, llm, case, reading) if reading else None


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="eqt.case")
    ap.add_argument("command", choices=["list", "show", "approve", "reject", "reply", "reset"])
    ap.add_argument("case_id", nargs="?")
    ap.add_argument("--by", default="")
    ap.add_argument("--role", default="ops_lead")
    ap.add_argument("--file")
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args(argv)
    if a.command in ("approve", "reject", "reply", "reset"):
        guard.refuse_walkthrough()
    if a.command == "reset":
        print("removed:", reset() or "nothing")
        return
    with store.locked() if a.command in ("approve", "reject", "reply") else nullcontext():
        cases = store.load()
        if a.command == "list":
            for c in cases:
                print(f"{c.priority:>2}  {c.case_id:<45} {c.status:<20} "
                      f"${c.exposure.historical_usd:>12,.0f}  {c.title}")
            return
        if not a.case_id:
            ap.error(f"{a.command} needs a case id")
        case = store.get(cases, a.case_id)
        if a.command == "show":
            print(case.model_dump_json(indent=1, exclude={"evidence", "breach"}))
            return
        if a.command in ("approve", "reject"):
            if not a.by:
                ap.error("--by is required: an approval has a name on it")
            sent = approve(case, a.by, a.role, a.command == "approve")
        else:
            if not a.file:
                ap.error("reply needs --file")
            sent = reply(connect(), LLM(Ledger(), replay=a.replay), case, Path(a.file).read_text())
        store.save(cases)
    print(f"{case.case_id}: {case.status}" + (f", sent {sent}" if sent else ""))


if __name__ == "__main__":
    try:
        main()
    except store.StateConflict as refused:
        raise SystemExit(str(refused))
