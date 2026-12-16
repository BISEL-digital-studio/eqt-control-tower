"""ReplyReader: extracts what a merchant committed to. Code then decides what
counts: a deal is confirmed only if it was approved and the reply names it."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from eqt.agents.common import facts_json
from eqt.agents.llm import LLM

NAME = "reply_reader"
SYSTEM = (
    "You read a merchant's reply to a marketplace about deals wrongly marked Final Sale. "
    "Extract only what the merchant actually says. A deal is confirmed only if the merchant "
    "states it has been or will be changed. Deals they postpone, question or refuse are not "
    "confirmed. Copy deal ids exactly."
)


class ReplyReading(BaseModel):
    intent: Literal["confirms_all", "confirms_partial", "refuses", "question"]
    confirmed_deal_ids: list[str]
    declined_deal_ids: list[str] = Field(description="Deals postponed, questioned or refused.")
    declined_reason: str = Field(description="The merchant's reason, or empty.")
    commitment_summary: str = Field(description="One sentence.")
    tone_note: str = Field(description="One sentence on how to write to this merchant next.")


def read(llm: LLM, merchant_id: str, approved: list[str], reply: str) -> ReplyReading | None:
    prompt = f"DEALS WE ASKED ABOUT:\n{facts_json({'deal_ids': approved})}\n\nREPLY:\n{reply}"
    return llm.structured(NAME, "specialist", SYSTEM, prompt, ReplyReading, signal=merchant_id)


def guard(reading: ReplyReading, approved: list[str], reply: str) -> list[str]:
    if reading.intent in ("refuses", "question"):
        return []
    named = set(re.findall(r"\bD-[0-9A-F]{8}\b", reply)) - set(reading.declined_deal_ids)
    return sorted(set(reading.confirmed_deal_ids) & set(approved) & named)


def operations_reading(body: str) -> list[dict]:
    """Conservative local reading for free text without a matching replay fixture."""
    from datetime import date

    rows = []
    for part in re.split(r"(?<=[.!?;])\s+|\n+|\s+and\s+(?=(?:we|I) will\b)", body, flags=re.I):
        quote = part.strip()
        if not quote:
            continue
        text = quote.lower().replace("’", "'")
        tags = []
        for tag, pattern in {
            "refusal": r"\b(refuse|decline|won't|cannot|can't|will not|withdraw)\b",
            "disagreement": r"\b(disagree|dispute|incorrect)\b",
            "clarification": r"\?|\bclarify\b",
            "explanation": r"\b(because|due to|since)\b",
            "evidence reference": r"\b(attached|evidence|receipt|screenshot|ticket|reference)\b",
            "uncertain": r"\b(might|may|try|if|hope|possibly|probably|expect|look into|unless|not|but)\b",
        }.items():
            if re.search(pattern, text):
                tags.append(tag)
        dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text)
        due = None
        if len(dates) == 1 and re.search(r"\b(?:by|on|before) " + dates[0], text):
            try:
                if "before " not in text:
                    due = date.fromisoformat(dates[0]).isoformat()
            except ValueError:
                pass
        if dates and not due:
            tags.append("conflicting dates" if len(dates) > 1 else "check date")
        match = re.match(r"^(we|i)(?: will|'ll| commit to) (.+)", text)
        candidate = bool(match and not set(tags).difference({"evidence reference", "explanation"})
                         and re.match(r"(fix|correct|update|remove|provide|send|investigate|review|change|submit|replace|resolve)\b", match[2]))
        rows.append(dict(quote=quote, tags=tags or ["review wording"], candidate=candidate,
                         action=quote[match.start(2):] if match else None,
                         party="Merchant" if match else None, due=due if candidate else None))
    return rows
