"""Offline audit of the committed demonstration. No model judge or provider calls."""
from __future__ import annotations

import json
import re
from collections import Counter
from math import isclose

from eqt import demo
from eqt.agents.common import unverified_numbers
from eqt.agents.schemas import Finding
from eqt.agents.tools import merchant_profile
from eqt.api import artifacts, casefile
from eqt.config import ROOT
from eqt.data import connect, query
from eqt.gate import approval
from eqt.quality.builder import build
from eqt.quality.case import QualityCase
from eqt.sentinel import run_all

# Annotated from seeds/replies/M-928E726A.txt, independent of the model output.
CHANGED = {"D-06CD6682", "D-12666A7D", "D-6A62D8B4", "D-761C3062", "D-7F9CFFF9"}
HELD = {"D-807D37BA", "D-98DB8DA2", "D-FA100F23"}
IDS = re.compile(r"\bD-[0-9A-F]{8}\b")
RISK = re.compile(
    r"\b(caus(?:e[ds]|ing)|result(?:s|ed|ing) in|drove|driven by|guarantee\w*|"
    r"savings?|will (?:reduce|cut|save|lower|prevent))\b", re.I
)


def routing_ok(f: Finding) -> bool:
    """Minimum applicable plan plus allowed optional specialists, per demo scope."""
    merchant = f.scope.startswith("M-")
    required, optional = {
        "policy_misconfig": ({"deal_auditor", "merchant_comms"}, {"root_cause", "blast_radius"})
        if merchant else ({"root_cause", "blast_radius"}, set()),
        "merchant_drift": ({"merchant_comms"} if merchant else set(), set()),
        "repeat_root_cause": ({"root_cause"}, set()),
        "silent_value_loss": (set(), set()),
    }[f.signal_type]
    calls = [c.specialist for c in f.decision.calls]
    return (f.decided_by == "orchestrator" and required <= set(calls) <= required | optional
            and len(calls) == len(set(calls))
            and ("merchant_comms" not in calls or calls[-1] == "merchant_comms")
            and calls == [r.specialist for r in f.results]
            and all(r.status == "ok" for r in f.results))


def claims(text, facts):
    return {"unmatched_numbers": unverified_numbers(text, facts),
            "review_terms": RISK.findall(text)}


def decision_ok(case, rebuilt):
    a = case.approval
    if case.action != rebuilt.action or a.required != rebuilt.approval.required:
        return False
    if case.action and case.action.deal_ids:
        if (case.action.new_policy != "refundable"
                or set(case.action.deal_ids) != set(rebuilt.breach.breaching_ids)):
            return False
    if a.decision in ("approved", "rejected"):
        if not (a.by.strip() and a.role in approval.APPROVER_ROLES and a.required):
            return False
        if a.decision == "approved":
            return (case.action is not None and set(a.deal_ids) == set(case.action.deal_ids)
                    and case.status in {"approved", "awaiting_reply", "partially_remediated", "config_verified"})
        return case.status == "rejected" and not a.deal_ids
    return (a == rebuilt.approval and case.status == rebuilt.status
            and not any(h.startswith("sent ") for h in case.history))


def correspondence(con, case):
    reply = casefile._reply(case.model_dump(mode="json"))
    reading = reply["reading"]
    predicted = set(reading["confirmed_deal_ids"])
    memory = {m["section"]: " ".join(m["entries"])
              for m in casefile._memory(artifacts.run_dir(), case.scope)}
    messages = casefile._messages(artifacts.run_dir(), case.case_id)
    body = messages[1]["body"] if len(messages) == 2 else ""
    prose = body.partition("Recorded to date")[0]
    rows = query(con, casefile.DEALS_SQL.format(marks=",".join("?" * len(HELD))), sorted(HELD))
    totals = (f"Total: {sum(r['orders'] for r in rows)} orders, "
              f"${sum(r['refunded_usd'] for r in rows):,.2f} refunded, "
              f"{sum(r['contacts'] for r in rows)} contacts.")
    facts = {"changed": len(CHANGED), "held": len(HELD),
             "merchant": merchant_profile(con, case.scope)["merchant_name"]}
    checks = {
        "reply_labels": (reading["intent"] == "confirms_partial"
                         and set(reading["declined_deal_ids"]) == HELD
                         and set(reply["counted"]) == CHANGED),
        "memory_changed": set(IDS.findall(memory.get("What worked", ""))) == CHANGED,
        "memory_held": set(IDS.findall(memory.get("What failed", ""))) == HELD,
        "memory_commitments": set(IDS.findall(memory.get("Open commitments", ""))) == HELD,
        "memory_reason": "finance" in memory.get("What failed", "").lower(),
        "memory_tone": bool(memory.get("Tone that works")),
        "followup_scope": (len(messages) == 2 and all(m["to"] == case.scope for m in messages)
                           and set(IDS.findall(messages[0]["body"])) == CHANGED | HELD
                           and set(IDS.findall(body)) == HELD
                           and approval.covers(case, sorted(CHANGED | HELD))),
        "followup_totals": len(rows) == len(HELD) and totals in body,
        "followup_acknowledgement": "thank" in prose.lower() and "5 deals" in prose,
        "followup_finance": "financ" in prose.lower() and "do not currently have an estimate" in prose,
        "followup_request": "?" in prose and "review" in prose and "3 open deals" in prose,
        "followup_claims": not any(claims(prose, facts).values()),
        "verification": (case.verification.remaining_breaches == len(HELD)
                         and case.verification.configuration == "failed"
                         and case.status == "partially_remediated"),
    }
    return {"true_positive": len(predicted & CHANGED), "predicted": len(predicted),
            "expected": len(CHANGED), "checks": checks}


def evaluate():
    if artifacts.run_dir().resolve() != (ROOT / "runs" / artifacts.DEMO_RUN).resolve():
        raise ValueError("Unset EQT_RUN_DIR to evaluate the committed demo")
    cases = [QualityCase.model_validate(c) for c in artifacts.cases()]
    findings = [Finding.model_validate(f) for f in artifacts.load("findings.json")]
    audit, reviews = {}, {}
    with connect() as con:
        signals = {(s.type, s.scope): s for s in run_all(con)}
        chosen = [signals[f.signal_type, f.scope] for f in findings]
        rebuilt = {c.case_id: c for c in build(con, chosen, findings)}
        if len(cases) != len(rebuilt) or set(rebuilt) != {c.case_id for c in cases} or len(rebuilt) != len(findings):
            raise ValueError("Case and finding inventory mismatch")
        for c in cases:
            expected = rebuilt[c.case_id]
            f = next(f for f in findings if (f.signal_type, f.scope) == (c.signal_type, c.scope))
            e, fresh = c.evidence, expected.evidence
            checks = {
                "routing": routing_ok(f),
                "evidence": (c.breach == expected.breach and not c.breach.passed
                             and c.standard_id == expected.standard_id and e.metric == fresh.metric
                             and isclose(e.value, fresh.value) and e.row_counts == fresh.row_counts
                             and e.sql == fresh.sql and bool(e.sql)),
                "exposure": c.exposure == expected.exposure,
                "decision": decision_ok(c, expected),
                "trace": (bool(c.history) and c.verification.customer_outcome == "pending"
                          and (not c.approval.by or any(c.approval.by in h for h in c.history))),
            }
            if expected.hypotheses:
                checks["hypotheses"] = (c.hypotheses == expected.hypotheses
                                        and len(c.hypotheses) == 4 and bool(c.action and c.action.caveat))
            for r in f.results:
                if not r.narrative:
                    continue
                text = " ".join(v for v in r.narrative.values() if isinstance(v, str))
                key = f"{c.case_id}/{r.specialist}"
                reviews[key] = claims(text, r.facts)
                if r.specialist == "root_cause" and expected.hypotheses:
                    checks["uncertainty"] = "not established" in r.narrative["case_summary"].lower()
            audit[c.case_id] = {"checks": checks, "status": c.status, "approver": c.approval.by,
                                "history": c.history, "standard": c.standard_id,
                                "hypotheses": {h.name: h.verdict for h in c.hypotheses},
                                "action": c.action.model_dump() if c.action else None,
                                "evidence": {"metric": e.metric, "value": e.value, "sql": e.sql},
                                "verification": c.verification.model_dump(),
                                "exposure": c.exposure.model_dump(), "decision": c.approval.decision}
        mail = correspondence(con, next(c for c in cases if c.case_id == demo.CASE_ID))
    passed, total = Counter(), Counter()
    for item in audit.values():
        total.update(item["checks"].keys())
        passed.update(item["checks"])
    return {"run": artifacts.DEMO_RUN, "cases": audit, "correspondence": mail,
            "metrics": {k: [passed[k], total[k]] for k in total},
            "narratives": len(reviews),
            "review": {k: v for k, v in reviews.items() if any(v.values())}}


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2, sort_keys=True))
