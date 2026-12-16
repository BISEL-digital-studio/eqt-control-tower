"""Append-only snapshot, specification and measurement records in the plan database.

Protocol v2 has its own tables. The v1 tables are read and never written, so earlier
records keep their shape and remain readable if this change is reverted.
"""
from __future__ import annotations

import json
import sqlite3

from eqt.data import snapshots as files
from eqt.quality.actions import Conflict

SPECS, MEASUREMENTS = "measurement_specs_v2", "measurements_v2"
LEGACY_SPECS, LEGACY_MEASUREMENTS = "measurement_specs", "measurements"


def _spec_table(name: str) -> str:
    return """id TEXT PRIMARY KEY, plan_id TEXT NOT NULL,
        request_id TEXT UNIQUE NOT NULL, signature TEXT NOT NULL, record TEXT NOT NULL"""


def _measurement_table(specs: str) -> str:
    return f"""id TEXT PRIMARY KEY, spec_id TEXT NOT NULL REFERENCES {specs}(id),
        snapshot_id TEXT NOT NULL REFERENCES snapshots(id), request_id TEXT UNIQUE NOT NULL,
        signature TEXT NOT NULL, record TEXT NOT NULL, UNIQUE (spec_id, snapshot_id)"""


TABLES = {
    "snapshots": """id TEXT PRIMARY KEY, as_of TEXT NOT NULL,
        origin TEXT NOT NULL CHECK (origin IN ('original','synthetic')), path TEXT NOT NULL,
        registered_by TEXT NOT NULL, registered_at TEXT NOT NULL""",
    SPECS: _spec_table(SPECS),
    MEASUREMENTS: _measurement_table(SPECS),
}


class Missing(LookupError):
    pass


def create(con) -> None:
    """Tables appear on the first write. Triggers refuse later edits and deletions."""
    for name, columns in TABLES.items():
        con.execute(f"CREATE TABLE IF NOT EXISTS {name} ({columns})")
        for operation in ("UPDATE", "DELETE"):
            con.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_no_{operation.lower()} "
                        f"BEFORE {operation} ON {name} "
                        f"BEGIN SELECT RAISE(ABORT, '{name} is append-only'); END")


def has(con, table: str) -> bool:
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                            (table,)).fetchone())


def register(con, row: dict) -> dict:
    """Idempotent for identical metadata. A digest cannot be relabelled.

    The original dataset is read from configuration, so its location is not part of its identity.
    """
    create(con)
    old = con.execute("SELECT * FROM snapshots WHERE id=?", (row["id"],)).fetchone()
    if old:
        same = (old["origin"], old["as_of"]) == (row["origin"], row["as_of"])
        if not same or (row["origin"] != "original" and old["path"] != row["path"]):
            raise Conflict("This content is already registered with a different origin, date or place.")
        return dict(old)
    files.lineage(row, snapshots(con))
    con.execute("INSERT INTO snapshots VALUES (:id,:as_of,:origin,:path,:registered_by,:registered_at)",
                row)
    return row


def snapshots(con) -> list[dict]:
    if not has(con, "snapshots"):
        return []
    return [dict(r) for r in con.execute("SELECT * FROM snapshots ORDER BY as_of, rowid")]


def snapshot(con, sid: str) -> dict:
    row = next((s for s in snapshots(con) if s["id"] == sid), None)
    if not row:
        raise Missing("Unknown snapshot.")
    return row


def _records(con, table: str, where: str = "", params: tuple = ()) -> list[dict]:
    if not has(con, table):
        return []
    rows = con.execute(f"SELECT record FROM {table} {where} ORDER BY rowid", params)
    return [json.loads(r[0]) for r in rows]


def specs(con, plan_id: str | None = None) -> list[dict]:
    """Specifications of one plan or of all plans, earlier protocol first."""
    where, params = ("WHERE plan_id=?", (plan_id,)) if plan_id else ("", ())
    return _records(con, LEGACY_SPECS, where, params) + _records(con, SPECS, where, params)


def spec(con, spec_id: str) -> dict:
    found = [s for s in specs(con) if s["id"] == spec_id]
    if not found:
        raise Missing("Unknown measurement specification.")
    return found[0]


def measurements(con, spec_id: str) -> list[dict]:
    return (_records(con, LEGACY_MEASUREMENTS, "WHERE spec_id=?", (spec_id,))
            + _records(con, MEASUREMENTS, "WHERE spec_id=?", (spec_id,)))


def retry(con, table: str, request_id: str, signature: str) -> dict | None:
    """The saved response for an exact retry. A reused key with new content is a conflict."""
    for name in (SPECS, MEASUREMENTS, LEGACY_SPECS, LEGACY_MEASUREMENTS):
        row = has(con, name) and con.execute(
            f"SELECT signature, record FROM {name} WHERE request_id=?", (request_id,)).fetchone()
        if row:
            if name != table or row["signature"] != signature:
                raise Conflict("Request ID was already used with different content.")
            return json.loads(row["record"])
    return None


def add_spec(con, record: dict, request_id: str, signature: str) -> None:
    create(con)
    con.execute(f"INSERT INTO {SPECS} VALUES (?,?,?,?,?)",
                (record["id"], record["plan_id"], request_id, signature, json.dumps(record)))


def add_measurement(con, record: dict, request_id: str, signature: str) -> None:
    create(con)
    try:
        con.execute(f"INSERT INTO {MEASUREMENTS} VALUES (?,?,?,?,?,?)",
                    (record["id"], record["spec_id"], record["snapshot_id"], request_id, signature,
                     json.dumps(record)))
    except sqlite3.IntegrityError as exc:
        raise Conflict("This specification was already evaluated with that snapshot.") from exc
