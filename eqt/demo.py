"""The whole case, end to end, from a clean state.

python -m eqt.demo            live: calls the models for anything not cached
python -m eqt.demo --replay   cached outputs only, no API key needed

It always works in a new temporary state directory, so it never reads or changes
data/ or EQT_STATE_DIR.

The approval is scripted and the merchant reply is a seeded file. Both are
simulations; `python -m eqt.case` does the same steps by hand.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile

from eqt import case as cli
from eqt import run
from eqt.agents.llm import LLM
from eqt.config import ROOT, state_dir
from eqt.data import connect
from eqt.obs.ledger import Ledger
from eqt.quality import store

MERCHANT = "M-928E726A"
CASE_ID = f"QC-CATALOG-01-{MERCHANT}"
REPLY = ROOT / "seeds" / "replies" / f"{MERCHANT}.txt"


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(prog="eqt.demo")
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args(argv)

    if a.replay:  # the committed cache is Gemini output, whatever .env says
        for role in ("ORCHESTRATOR", "SPECIALIST"):
            os.environ[f"EQT_{role}_PROVIDER"], os.environ[f"EQT_{role}_MODEL"] = "gemini", ""
    operational = os.environ.get("EQT_STATE_DIR")
    os.environ["EQT_STATE_DIR"] = tempfile.mkdtemp(prefix="eqt-demo-")
    print(f"Demo state, separate from operational state: {os.environ['EQT_STATE_DIR']}")
    try:
        return rehearse(a)
    finally:
        if operational is None:
            os.environ.pop("EQT_STATE_DIR", None)
        else:
            os.environ["EQT_STATE_DIR"] = operational


def rehearse(a: argparse.Namespace) -> dict:
    summary = run.main(["--replay"] if a.replay else [])
    if summary["errors"]:
        raise SystemExit("A model call failed; stopping before the loop.")
    cases = store.load()
    case = store.get(cases, CASE_ID)

    print(f"\nScripted approval of {CASE_ID}: {', '.join(case.approval.reasons)}")
    first = cli.approve(case, "demo operator (scripted)", "ops_lead")
    ledger = Ledger()
    second = cli.reply(connect(), LLM(ledger, replay=a.replay), case, REPLY.read_text())
    store.save(cases)

    out = ROOT / "runs" / summary["run"]
    for name in ("outbox", "memory"):
        shutil.copytree(state_dir() / name, out / name, dirs_exist_ok=True)
    (out / "cases.json").write_text(json.dumps([c.model_dump(mode="json") for c in cases], indent=1))
    (out / "ledger_loop.json").write_text(json.dumps(
        {"entries": [e.model_dump() for e in ledger.entries], "totals": ledger.totals()}, indent=1))
    result = {"run": summary["run"], "case": case.case_id, "status": case.status,
              "emails": [first, second],
              "configuration": case.verification.configuration,
              "remaining_breaches": case.verification.remaining_breaches,
              "customer_outcome": case.verification.customer_outcome,
              "list_usd": round(summary["list_usd"] + ledger.totals()["list_usd"], 6)}
    print(json.dumps(result, indent=1))
    return result


if __name__ == "__main__":
    try:
        main()
    except store.StateConflict as refused:
        raise SystemExit(str(refused))
