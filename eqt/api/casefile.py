"""One case with everything behind it: signal, evidence, messages, memory, checks."""
from __future__ import annotations

import re

from eqt import demo
from eqt.agents import reply_reader
from eqt.agents.llm import LLM
from eqt.api import artifacts, integrations, journey, overview, workspace
from eqt.api.reproduce import confirmed_deals
from eqt.data import connect, query
from eqt.obs.ledger import Ledger
from eqt.quality.standards import STANDARDS
from eqt.sentinel import run_all

DEALS_SQL = """
SELECT d.deal_id, d.deal_title, d.category, d.sale_policy, d.is_final_sale_misconfigured AS flagged,
       count(o.order_id) AS orders, coalesce(sum(o.refund_amount_usd), 0) AS refunded_usd,
       (SELECT count(*) FROM cs_contacts c JOIN orders x USING (order_id)
        WHERE x.deal_id = d.deal_id) AS contacts
FROM deals d LEFT JOIN orders o USING (deal_id)
WHERE d.deal_id IN ({marks}) GROUP BY ALL ORDER BY d.deal_id
"""


def _messages(root, case_id: str) -> list[dict]:
    out = []
    for path in sorted((root / "outbox").glob(f"{case_id}-*.txt")):
        head, _, body = path.read_text().partition("\n\n")
        fields = dict(line.split(": ", 1) for line in head.splitlines())
        out.append({"file": path.name, "to": fields.get("To", ""),
                    "subject": fields.get("Subject", ""), "body": body.strip()})
    return out


def _memory(root, scope: str) -> list[dict]:
    path = root / "memory" / f"{scope}.md"
    if not path.exists():
        return []
    blocks = re.split(r"^## ", path.read_text(), flags=re.M)[1:]
    return [{"section": b.splitlines()[0],
             "entries": [x[2:] for x in b.splitlines()[1:] if x.startswith("- ")]} for b in blocks]


def _reply(case: dict) -> dict | None:
    """The seeded reply and what ReplyReader extracted, replayed from the cache."""
    if case["case_id"] != demo.CASE_ID:
        return None
    if not any(h.startswith("reply read") for h in case["history"]):
        return {"loaded": False}
    text, approved = demo.REPLY.read_text(), case["approval"]["deal_ids"]
    with workspace.replaying():
        reading = reply_reader.read(LLM(Ledger(), replay=True), case["scope"], approved, text)
    return {"loaded": True, "text": text, "reading": reading.model_dump(),
            "counted": reply_reader.guard(reading, approved, text)}


def _outstanding(case: dict, remaining: list[str], measured: dict | None) -> list[str]:
    status, out = case["status"], []
    if status == "awaiting_approval":
        out.append("A person has to approve or reject the recommended action.")
    elif status == "rejected":
        return ["The action was rejected. Nothing was sent and no deal was changed."]
    elif status == "awaiting_reply":
        out.append("Waiting for the merchant to answer the first email.")
    elif status == "partially_remediated":
        out.append(f"{len(remaining)} deals are still Final Sale: {', '.join(remaining)}. "
                   "The follow-up asks the merchant for the outcome of their review.")
    elif status == "open":
        out.append("No action has been proposed for approval.")
    if not measured:
        out.append("Customer outcome is not measured: no orders exist after any correction.")
    elif not journey.evaluated(measured):
        out.append("Customer outcome is pending: there is not enough follow-up data to judge it.")
    return out


class UnknownCase(KeyError):
    pass


def build(case_id: str) -> dict:
    with workspace.LOCK:
        walking = workspace.active()
        cases = workspace.cases() if walking else artifacts.cases()
        root = workspace.root() if walking else artifacts.run_dir()
        case = next((c for c in cases if c["case_id"] == case_id), None)
        if case is None:
            raise UnknownCase(case_id)
        con, scope = connect(), case["scope"]
        names = {r["merchant_id"]: r["merchant_name"] for r in query(
            con, "SELECT merchant_id, merchant_name FROM merchants")}
        figures = overview._queue(con, [case], names, run_all(con), root)[0]
        same = lambda x, kind: x[kind] == case["signal_type"] and x["scope"] == scope
        signal = next(s for s in artifacts.load("signals.json") if same(s, "type"))
        finding = next(f for f in artifacts.load("findings.json") if same(f, "signal_type"))
        merchant, deals = None, []
        if scope in names:
            merchant = query(con, "SELECT merchant_id, merchant_name, status, quality_trajectory "
                                  "FROM merchants WHERE merchant_id = ?", [scope])[0]
        ids = (case["action"] or {}).get("deal_ids", []) if merchant else []
        confirmed = confirmed_deals(root, scope, ids)
        if ids:
            deals = query(con, DEALS_SQL.format(marks=",".join("?" * len(ids))), ids)
            for d in deals:
                d["confirmed"] = d["deal_id"] in confirmed
        remaining = [i for i in case["breach"]["breaching_ids"] if i not in confirmed]
        std = STANDARDS[case["standard_id"]]
        decision = case["approval"]["decision"]
        walk_case = walking and case_id == demo.CASE_ID
        mode = "walkthrough" if walking else "recorded"
        story = journey.build(mode, case, confirmed)
        return {
            "mode": mode, "journey": story, "helpdesk": integrations.signals(case, confirmed),
            "walkthrough_case": demo.CASE_ID, "role": workspace.ROLE,
            "case": case, "figures": figures, "merchant": merchant,
            "standard": {"id": std.id, "name": std.name, "owner": std.owner},
            "signal": {k: signal[k] for k in ("type", "title", "severity", "exposure_usd")},
            # Saved model output from the recorded run. Showing it makes no new call.
            "ai": {"run": artifacts.load("run.json")["run"],
                   "results": [{"specialist": r["specialist"], "model": r.get("model", ""),
                                "narrative": r.get("narrative") or {}} for r in finding["results"]]},
            "routing": {"decided_by": finding["decided_by"],
                        "rationale": finding["decision"]["rationale"],
                        "results": [{"specialist": r["specialist"], "status": r["status"]}
                                    for r in finding["results"]]},
            "deals": deals, "confirmed": confirmed, "remaining": remaining if confirmed else [],
            "emails": _messages(root, case_id), "memory": _memory(root, scope),
            "reply": _reply(case),
            "outstanding": _outstanding(case, remaining, story["measured"]),
            "can": {"decide": walk_case and decision == "pending",
                    "reply": walk_case and case["status"] == "awaiting_reply"},
        }
