"""The intervention loop: send, read the reply, correct, re-check, follow up."""
from __future__ import annotations

import duckdb

from eqt.agents import deal_auditor, merchant_comms, reply_reader
from eqt.agents.llm import LLM
from eqt.agents.schemas import SpecialistResult
from eqt.comms.transport import LocalOutbox, Transport
from eqt.gate import approval
from eqt.memory import store as memory
from eqt.quality import overlay
from eqt.quality.case import QualityCase, Verification
from eqt.quality.standards import check
from eqt.sentinel.signal import Signal

VERIFY_BASIS = ("Source catalog plus the merchant-confirmed correction overlay. No production "
                "catalog was read, so this confirms the configuration we were told about.")


def send(case: QualityCase, draft: dict, deal_ids: list[str],
         transport: Transport | None = None) -> str:
    """Send `draft` about `deal_ids`, only inside what a human approved."""
    if not approval.covers(case, deal_ids):
        raise approval.ApprovalError(f"{case.case_id}: approval does not cover these deals")
    body = f"{draft['body']}\n\nDeals in question: {', '.join(deal_ids)}"
    name = (transport or LocalOutbox()).send(case.case_id, case.scope, draft["subject"], body)
    memory.append(case.scope, "Incidents", f"{case.case_id} {case.standard_id}: {case.title}")
    memory.append(case.scope, "Root causes seen", "Final Sale misconfiguration")
    memory.append(case.scope, "What we tried",
                  f"{name}: \"{draft['subject']}\" ({draft['tone']} tone) asked about "
                  f"{', '.join(deal_ids)}")
    if case.status != "partially_remediated":  # a follow-up does not undo progress
        case.status = "awaiting_reply"
    case.history.append(f"sent {name}")
    return name


def ingest_reply(con: duckdb.DuckDBPyConnection, llm: LLM, case: QualityCase,
                 reply: str) -> reply_reader.ReplyReading | None:
    if case.status not in ("awaiting_reply", "partially_remediated"):
        raise approval.ApprovalError(f"{case.case_id} is not waiting for a reply")
    approved = case.approval.deal_ids
    reading = reply_reader.read(llm, case.scope, approved, reply)
    if reading is None:
        return None
    done = [d for row in overlay.load() if row["case_id"] == case.case_id for d in row["deal_ids"]]
    confirmed = [d for d in reply_reader.guard(reading, approved, reply) if d not in done]
    if confirmed:
        overlay.add(case.case_id, confirmed, case.action.new_policy, "merchant_reply")
        memory.append(case.scope, "What worked",
                      f"Merchant confirmed {', '.join(confirmed)} after our email")
    overlay.apply(con)
    after = check(con, case.standard_id, case.scope)
    remaining = after.breaching_ids
    if remaining:
        memory.append(case.scope, "What failed", f"Not yet changed: {', '.join(remaining)}. "
                      f"Merchant's reason: {reading.declined_reason or 'none given'}")
        memory.append(case.scope, "Open commitments",
                      f"Resolve {', '.join(remaining)}. {reading.commitment_summary}")
    memory.append(case.scope, "Tone that works", reading.tone_note)
    case.verification = Verification(
        configuration="passed" if after.passed else "failed",
        remaining_breaches=len(remaining), basis=VERIFY_BASIS)
    case.status = ("config_verified" if after.passed else
                   "partially_remediated" if confirmed or done else "awaiting_reply")
    case.history.append(f"reply read: {len(confirmed)} confirmed, {len(remaining)} still breaching")
    return reading


def follow_up(con: duckdb.DuckDBPyConnection, llm: LLM, case: QualityCase,
              reading: reply_reader.ReplyReading) -> str | None:
    """Re-trigger DealAuditor on what is left, then write the second email from memory."""
    remaining = check(con, case.standard_id, case.scope).breaching_ids
    if not remaining:
        return None
    signal = Signal(
        type=case.signal_type, standard_id=case.standard_id, scope=case.scope,
        title=f"{len(remaining)} Final Sale deals still to resolve after your reply",
        severity=case.severity, exposure_usd=case.exposure.historical_usd, evidence=case.evidence)
    heard = SpecialistResult(
        specialist="reply_reader", signal_type=signal.type, scope=signal.scope, status="ok",
        facts={"deals_confirmed": case.breach.value - len(remaining),
               "deals_still_open": len(remaining)}, narrative=reading.model_dump())
    audit = deal_auditor.run(con, signal, llm, [heard])
    if audit.status != "ok":
        return None
    draft = merchant_comms.follow_up(con, signal, llm, heard, audit)
    if not draft.narrative:
        return None
    if draft.note.startswith("unverified"):  # fail closed: nobody reviews this one
        case.history.append(f"follow-up held, not sent: {draft.note}")
        return None
    case.history.append(f"follow-up drafted: {draft.note}")
    return send(case, draft.narrative, remaining)
