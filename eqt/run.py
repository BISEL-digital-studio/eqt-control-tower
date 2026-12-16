"""Pipeline entry point: sentinel -> orchestrator -> specialists -> runs/<timestamp>/.

python -m eqt.run --dry-run      prompts and plans, no model calls
python -m eqt.run --replay       only cached model outputs, no API key needed
python -m eqt.run --fixtures     run against tests/fixtures instead of dataset/

Saved cases are never replaced or removed. A run that would differ from them is
refused; --replace-state only adds cases that are new, and refuses if a saved
case's evidence differs.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone

from eqt.agents.llm import LLM
from eqt.agents.orchestrator import handle
from eqt.agents.routing import routes
from eqt.config import ROOT
from eqt.data import connect
from eqt.obs.ledger import Ledger
from eqt.quality import guard
from eqt.quality.store import StateConflict
from eqt.quality.builder import build
from eqt.sentinel import Signal, run_all


def select(signals: list[Signal], per_type: int) -> list[Signal]:
    """Platform signals plus the top `per_type` scoped signals of each type by exposure."""
    out = [s for s in signals if s.scope == "platform"]
    for t in sorted({s.type for s in signals}):
        scoped = sorted((s for s in signals if s.type == t and s.scope != "platform"),
                        key=lambda s: -s.exposure_usd)
        out.extend(scoped[:per_type])
    return out


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(prog="eqt.run")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--fixtures", action="store_true")
    ap.add_argument("--per-type", type=int, default=2)
    ap.add_argument(guard.FLAG, action="store_true",
                    help="additive refresh: keep every saved case and add only new ones")
    a = ap.parse_args(argv)
    saves = not a.dry_run and not a.fixtures
    if saves:  # before any data load or model call
        guard.refuse_walkthrough()
        guard.refuse_early(a.replace_state)

    config = {k: vars(v) for k, v in routes().items()}  # fails fast on a bad provider name
    con = connect(ROOT / "tests" / "fixtures" if a.fixtures else None)
    signals = run_all(con)
    chosen = select(signals, a.per_type)
    ledger = Ledger()
    llm = LLM(ledger, dry_run=a.dry_run, replay=a.replay)
    findings = [handle(con, s, llm) for s in chosen]
    cases = build(con, chosen, findings)
    if saves:  # checked again under the lock: state may have changed while this run worked
        guard.publish(cases, a.replace_state)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    mode = "dry-run" if a.dry_run else "replay" if a.replay else "live"
    out = ROOT / "runs" / f"{stamp}-{mode}{'-fixtures' if a.fixtures else ''}"
    out.mkdir(parents=True, exist_ok=True)
    dump = lambda name, obj: (out / name).write_text(json.dumps(obj, indent=1, default=str))
    dump("signals.json", [s.model_dump(mode="json") for s in signals])
    dump("findings.json", [f.model_dump(mode="json") for f in findings])
    dump("cases.json", [c.model_dump(mode="json") for c in cases])
    dump("ledger.json", {"entries": [e.model_dump() for e in ledger.entries],
                         "totals": ledger.totals()})
    if a.dry_run:
        dump("prompts.json", [d.model_dump() for d in llm.dry_runs])
    t = ledger.totals()
    summary = {"run": out.name, "mode": mode, "routes": config,
               "signals": len(signals), "handled": len(findings), "cases": len(cases),
               "decided_by": {k: sum(f.decided_by == k for f in findings)
                              for k in ("orchestrator", "dry_run_default", "fallback_default")},
               "specialist_calls": sum(len(f.results) for f in findings),
               "calls_by_source": t["by_source"], "input_tokens": t["input_tokens"],
               "output_tokens": t["output_tokens"], "usd": t["usd"], "list_usd": t["list_usd"],
               "errors": llm.errors}
    dump("run.json", summary)
    print(json.dumps(summary, indent=1))
    if llm.errors:
        print(f"\n!! {len(llm.errors)} model call(s) failed. No other provider was tried. "
              f"See {out.name}/run.json", file=sys.stderr)
    return summary


if __name__ == "__main__":
    try:
        sys.exit(1 if main()["errors"] else 0)
    except StateConflict as refused:
        sys.exit(str(refused))
