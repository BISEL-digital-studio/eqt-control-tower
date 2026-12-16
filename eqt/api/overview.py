"""Everything the Control Tower shows, assembled from the run and the dataset."""
from __future__ import annotations

from collections import Counter

from eqt.agents import tools
from eqt.api import artifacts
from eqt.api.reproduce import remaining_after_reply, shown
from eqt.data import connect, query
from eqt.quality.standards import STANDARDS, check
from eqt.sentinel import run_all

TYPE_LABELS = {"policy_misconfig": "Final Sale misconfiguration",
               "merchant_drift": "Critical merchants still active",
               "repeat_root_cause": "Recurring escalation causes",
               "silent_value_loss": "Unredeemed voucher value"}
# Wording matters: none of these says the money is avoidable or saveable.
BASIS_LABELS = {"avoidable_cost": "Associated with misconfiguration",
                "observed_cost": "Observed refunds and contacts",
                "customer_value": "Unredeemed customer value"}
STANDARD_UNITS = {"STD-CATALOG-01": "misconfigured deals",
                  "STD-MERCHANT-01": "critical merchants active",
                  "STD-ESCALATION-01": "preventable repeat escalations",
                  "STD-VALUE-01": "of orders unredeemed"}


def _case_figures(con, c: dict, live: list, root) -> dict:
    """Recompute every number a queue row shows."""
    scope, e = c["scope"], c["exposure"]
    again = next((s for s in live if s.type == c["signal_type"] and s.scope == scope), None)
    now = check(con, c["standard_id"], scope)
    source = "cases.json, recomputed from the dataset"
    out = {
        "historical": shown(e["historical_usd"], again.exposure_usd if again else None, source,
                            "detector exposure for this scope"),
        "breach": shown(c["breach"]["value"], now.value, source, "standard query", 0.0001),
        "open": None, "remaining": None,
    }
    if e["open_order_usd"] is not None:
        orders = tools.open_order_exposure(con, None if scope == "platform" else scope,
                                           tools.misconfig_unit_cost(con))
        out["open"] = shown(e["open_order_usd"], orders["priced_exposure_usd"], source,
                            "open orders x unit cost")
    if c["verification"]["remaining_breaches"] is not None:
        out["remaining"] = shown(
            c["verification"]["remaining_breaches"],
            remaining_after_reply(root, scope, now.breaching_ids),
            "cases.json, checked against the memory file", "breaches minus confirmed deals")
    return out


def _queue(con, cases: list[dict], names: dict, live: list, root) -> list[dict]:
    rows = []
    for c in cases:
        scope = c["scope"]
        label = ("Platform" if scope == "platform"
                 else f"{scope} · {names[scope]}" if scope in names else scope)
        rows.append({
            "priority": c["priority"], "case_id": c["case_id"], "scope_label": label,
            "title": c["title"], "standard": STANDARDS[c["standard_id"]].name,
            "severity": c["severity"], "status": c["status"],
            "approval": c["approval"]["decision"],
            **_case_figures(con, c, live, root),
            "basis": BASIS_LABELS[c["exposure"]["basis"]],
            "configuration": c["verification"]["configuration"],
            "outcome": c["verification"]["customer_outcome"]})
    return rows


def _exposure(con, cases: list[dict], signals: list[dict], live: list) -> dict:
    case = next(c for c in cases if c["signal_type"] == "policy_misconfig"
                and c["scope"] == "platform")
    e = case["exposure"]
    again = next(s for s in live if s.type == "policy_misconfig" and s.scope == "platform")
    orders = tools.open_order_exposure(con, None, tools.misconfig_unit_cost(con))
    return {
        "case_id": case["case_id"],
        "historical": shown(e["historical_usd"], again.exposure_usd,
                            "cases.json, recomputed by the policy_misconfig detector",
                            "affected orders x (extra refund + extra contacts x contact cost)"),
        "affected_orders": again.evidence.row_counts["affected_orders"],
        "open": shown(e["open_order_usd"], orders["priced_exposure_usd"],
                      "cases.json, recomputed from orders.csv",
                      "orders not redeemed or refunded x unit cost per order"),
        "open_orders": shown(e["open_orders"], orders["open_orders"],
                             "cases.json, recomputed from orders.csv", "count of open orders"),
    }


def _coverage(cases: list[dict], signals: list[dict], live: list, run: dict) -> dict:
    found, opened = Counter(s["type"] for s in signals), Counter(c["signal_type"] for c in cases)
    again = Counter(s.type for s in live)
    return {
        "signals": shown(len(signals), len(live), "signals.json, recomputed by the detectors",
                         "count of signals"),
        "cases": shown(len(cases), run.get("cases"), "cases.json, checked against run.json",
                       "count of cases"),
        "by_type": [{"label": TYPE_LABELS[t], "cases": opened[t],
                     "signals": found[t] if found[t] == again[t] else None}
                    for t in TYPE_LABELS],
    }


def _standards(con, cases: list[dict]) -> list[dict]:
    platform = {c["standard_id"]: c["breach"]["value"] for c in cases if c["scope"] == "platform"}
    out = []
    for std in STANDARDS.values():
        now = check(con, std.id)
        kpi = shown(platform.get(std.id, now.value), now.value,
                    "standard query on the source data", f"breached when above {std.limit:g}",
                    tolerance=0.0001)
        out.append({"id": std.id, "name": std.name, "unit": STANDARD_UNITS[std.id],
                    "owner": std.owner, "limit": std.limit, "breached": not now.passed, **kpi})
    return out


def _cost(run: dict) -> dict:
    ledgers = [artifacts.load("ledger.json"), artifacts.load("ledger_loop.json")]
    entries = [e for lg in ledgers for e in lg["entries"]]
    total = sum(lg["totals"]["list_usd"] for lg in ledgers)
    paid = [e for e in entries if e["source"] == "api"]
    return {"list_usd": shown(round(total, 6), round(sum(e["list_usd"] for e in entries), 6),
                              "ledger.json and ledger_loop.json", "sum of list price per call",
                              tolerance=0.00001),
            "paid_calls": len(paid),
            "cached_calls": sum(e["source"] == "disk_cache" for e in entries),
            "models": sorted({f"{e['provider']}/{e['model']}" for e in paid})}


def build(cases: list[dict] | None = None, root=None) -> dict:
    """The recorded run by default, or the walkthrough's cases and memory."""
    con = connect()
    root = root or artifacts.run_dir()
    cases, signals = cases or artifacts.cases(), artifacts.load("signals.json")
    run, live = artifacts.load("run.json"), run_all(con)
    names = {r["merchant_id"]: r["merchant_name"]
             for r in query(con, "SELECT merchant_id, merchant_name FROM merchants")}
    standards = _standards(con, cases)
    conf = Counter(c["verification"]["configuration"] for c in cases)
    findings = artifacts.load("findings.json")
    chosen = sum(f["decided_by"] == "orchestrator" for f in findings)
    return {
        "run": {"id": run["run"], "handled": shown(run["handled"], len(findings),
                                                   "run.json, findings.json", "count"),
                "chosen_by_model": shown(run["decided_by"]["orchestrator"], chosen,
                                         "run.json, findings.json", "count")},
        "headline": {"breached": sum(s["breached"] for s in standards),
                     "standards": len(standards),
                     "awaiting": sum(c["approval"]["decision"] == "pending" for c in cases)},
        "exposure": _exposure(con, cases, signals, live),
        "coverage": _coverage(cases, signals, live, run),
        "queue": _queue(con, cases, names, live, root),
        "standards": standards,
        "verification": {"not_run": conf["not_run"], "failed": conf["failed"],
                         "passed": conf["passed"],
                         "outcome_pending": sum(c["verification"]["customer_outcome"] == "pending"
                                                for c in cases)},
        "cost": _cost(run),
    }
