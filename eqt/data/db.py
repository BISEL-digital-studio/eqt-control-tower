"""DuckDB over the raw CSVs. No ETL step: each table is loaded as-is from its file."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from eqt.config import dataset_dir

TABLES = ("merchants", "deals", "orders", "cs_contacts", "escalations", "chatbot_sessions")

# Pinned from the case's data dictionary so type sniffing can never flip a flag to INTEGER.
BOOL_COLS = {
    "deals": ("is_final_sale_misconfigured", "has_ai_review_summary"),
    "orders": ("is_refunded", "is_redeemed", "is_final_sale_misconfigured"),
    "cs_contacts": ("was_reopened",),
    "escalations": ("is_repeat_root_cause", "was_preventable", "customer_retained"),
    "chatbot_sessions": ("was_deflected", "is_false_deflection", "escalated_to_human",
                         "escalated_to_executive"),
}


def connect(path: Path | None = None) -> duckdb.DuckDBPyConnection:
    """In-memory DuckDB with one table per CSV, loaded straight from the file.

    Tables, not views: DuckDB 2.0 pushes casts like `flag::INT` down into the CSV
    reader and then fails to parse "True", so we load once and query the copy.
    """
    base = Path(path) if path else dataset_dir()
    missing = [f"{t}.csv" for t in TABLES if not (base / f"{t}.csv").exists()]
    if missing:
        raise FileNotFoundError(
            f"Dataset not found in {base}: missing {', '.join(missing)}. "
            "Copy the six case CSVs into dataset/ (or point EQT_DATASET_DIR at their folder) "
            "and run `python scripts/check_dataset.py`. See dataset/README.md.")
    con = duckdb.connect(":memory:")
    for t in TABLES:
        f = base / f"{t}.csv"
        types = ", ".join(f"'{c}': 'BOOLEAN'" for c in BOOL_COLS.get(t, ()))
        opts = f", types={{{types}}}" if types else ""
        con.execute(
            f"CREATE TABLE {t} AS SELECT * FROM "
            f"read_csv('{f.as_posix()}', header=true, sample_size=-1{opts})"
        )
    return con


def query(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None) -> list[dict]:
    """Run SQL and return rows as dicts."""
    cur = con.execute(sql, params or [])
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def scalar(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None) -> Any:
    return con.execute(sql, params or []).fetchone()[0]
