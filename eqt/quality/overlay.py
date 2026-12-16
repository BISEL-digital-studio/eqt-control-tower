"""Corrections applied on top of the source data, never to it.

Only the in-memory `deals` table changes. The CSVs stay as delivered and past
orders keep their flag, because a correction today does not rewrite history.
"""
from __future__ import annotations

import json

import duckdb

from eqt.config import state_dir
from eqt.quality import store


def path():
    return state_dir() / "state" / "overlay.json"


def load() -> list[dict]:
    return json.loads(path().read_text()) if path().exists() else []


def add(case_id: str, deal_ids: list[str], new_policy: str, source: str) -> None:
    with store.locked():
        rows = load() + [{"case_id": case_id, "deal_ids": sorted(deal_ids),
                          "new_policy": new_policy, "source": source}]
        store.publish(path(), json.dumps(rows, indent=1))


def apply(con: duckdb.DuckDBPyConnection) -> int:
    n = 0
    for row in load():
        for deal_id in row["deal_ids"]:
            con.execute("UPDATE deals SET sale_policy = ?, is_final_sale_misconfigured = FALSE "
                        "WHERE deal_id = ?", [row["new_policy"], deal_id])
            n += 1
    return n
