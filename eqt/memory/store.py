"""Per-merchant memory file: append-only markdown sections that agents read
before acting and write to afterwards."""
from __future__ import annotations

from eqt.config import state_dir

SECTIONS = ("Incidents", "Root causes seen", "What we tried", "What worked", "What failed",
            "Tone that works", "Open commitments")


def path(merchant_id: str):
    return state_dir() / "memory" / f"{merchant_id}.md"


def read(merchant_id: str) -> str:
    p = path(merchant_id)
    return p.read_text() if p.exists() else ""


def append(merchant_id: str, section: str, line: str) -> None:
    if section not in SECTIONS:
        raise ValueError(f"unknown memory section {section!r}")
    p = path(merchant_id)
    body = {s: [] for s in SECTIONS}
    current = None
    for raw in read(merchant_id).splitlines():
        if raw.startswith("## "):
            current = raw[3:]
        elif current and raw.startswith("- "):
            body[current].append(raw)
    entry = "- " + " ".join(line.split())
    if entry not in body[section]:
        body[section].append(entry)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"# {merchant_id}\n" + "".join(
        f"\n## {s}\n" + "".join(f"{x}\n" for x in body[s]) for s in SECTIONS))
