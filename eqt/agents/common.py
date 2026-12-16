"""Small helpers shared by the specialists."""
from __future__ import annotations

import json
import re

from eqt.sentinel.signal import Signal


def is_merchant(scope: str) -> bool:
    return scope.startswith("M-")


def _stable(o):
    """Round floats so parallel float sums (last-digit noise) never change a prompt,
    which would break the cache and --replay."""
    if isinstance(o, float):
        return round(o, 4)
    if isinstance(o, dict):
        return {k: _stable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_stable(v) for v in o]
    return o


def facts_json(facts: dict) -> str:
    return json.dumps(_stable(facts), indent=1, default=str, sort_keys=True)


def signal_brief(s: Signal) -> dict:
    """What a model is allowed to know about a signal: no raw id lists."""
    return {"type": s.type, "scope": s.scope, "title": s.title, "severity": s.severity.value,
            "exposure_usd": s.exposure_usd, "metric": s.evidence.metric,
            "value": s.evidence.value, "row_counts": s.evidence.row_counts,
            "details": {k: v for k, v in s.evidence.details.items() if not isinstance(v, list)}}


_NUM = re.compile(r"\d[\d,]*\.?\d*")


def _norm(n: str) -> str:
    n = n.replace(",", "").rstrip(".")
    try:
        f = float(n)
    except ValueError:
        return n
    return str(int(f)) if f == int(f) else f"{f:.2f}".rstrip("0")


def unverified_numbers(text: str, facts: dict) -> list[str]:
    """Numbers in model prose that do not appear in the facts it was given.

    Lenient on rounding: a prose number passes if it matches a fact rounded to
    0, 1 or 2 decimals, or a fact rate shown as a percentage.
    """
    allowed: set[str] = set()
    for raw in _NUM.findall(facts_json(facts)):
        try:
            f = float(raw.replace(",", ""))
        except ValueError:
            continue
        for v in (f, f * 100):
            for d in (0, 1, 2):
                allowed.add(_norm(f"{round(v, d)}"))
    return sorted({n for n in _NUM.findall(text) if _norm(n) not in allowed})


def llm_model(role: str) -> str:
    """'provider/model' for a role, as recorded on each SpecialistResult."""
    from eqt.agents.routing import route

    r = route(role)
    return f"{r.provider}/{r.model}"
