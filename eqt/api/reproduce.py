"""A figure is shown only if a second route to it gives the same answer."""
from __future__ import annotations

import re


def shown(value, recomputed, source: str, formula: str, tolerance: float = 0.01) -> dict:
    ok = value is not None and recomputed is not None and abs(value - recomputed) <= tolerance
    return {"value": value if ok else None, "source": source, "formula": formula,
            "withheld": "" if ok else f"not reproduced: artifact {value}, recomputed {recomputed}"}


def confirmed_deals(root, merchant_id: str, deal_ids: list[str]) -> list[str]:
    """The deals the memory file under `root` records as confirmed by the merchant."""
    path = root / "memory" / f"{merchant_id}.md"
    if not path.exists():
        return []
    worked = path.read_text().split("## What worked")[1].split("## ")[0]
    return sorted(set(deal_ids) & set(re.findall(r"D-[0-9A-F]{8}", worked)))


def remaining_after_reply(root, merchant_id: str, breaching_ids: list[str]) -> int | None:
    """Source breaches minus the deals the memory file records as confirmed."""
    if not (root / "memory" / f"{merchant_id}.md").exists():
        return None
    return len(breaching_ids) - len(confirmed_deals(root, merchant_id, breaching_ids))
