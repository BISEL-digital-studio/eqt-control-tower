"""Everything imported or attempted, appended and never rewritten.

A separate file from the case records, so a synchronisation cannot touch a decision,
a plan or a measurement.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from eqt.config import ROOT

TABLES = {
    "tickets": "account TEXT, ticket_id INTEGER, updated_at TEXT, fingerprint TEXT, record TEXT",
    "cursors": "account TEXT, cursor TEXT",
    "runs": "account TEXT, record TEXT",
    "audit": "account TEXT, at TEXT, actor TEXT, action TEXT, ok INTEGER, detail TEXT",
    "followups": "account TEXT, source TEXT, case_id TEXT, revision TEXT, plan_id TEXT, ticket_ids TEXT, at TEXT",
}


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def path() -> Path:
    return ROOT / Path(os.getenv("EQT_INTEGRATION_DIR", "data/integrations")) / "helpdesk.sqlite3"


@contextmanager
def transaction(write=False):
    db = path()
    if write:
        db.parent.mkdir(exist_ok=True, parents=True)
    if db.is_symlink():
        raise sqlite3.DatabaseError("Invalid integration database path.")
    empty = not write and not db.exists()  # reading never creates a file
    con = sqlite3.connect(":memory:" if empty else db, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            if write or empty:
                for name, columns in TABLES.items():
                    con.execute(f"CREATE TABLE IF NOT EXISTS {name} (seq INTEGER PRIMARY KEY, {columns})")
                    for verb in ("UPDATE", "DELETE"):
                        con.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_{verb.lower()} BEFORE {verb} ON {name} "
                                    "BEGIN SELECT RAISE(ABORT, 'integration history is append-only'); END")
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield con
    finally:
        con.close()


def insert(con, table: str, **values) -> int:
    names = ", ".join(values)
    marks = ", ".join("?" * len(values))
    return con.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(values.values())).lastrowid


def audit(con, account: str, actor: str, action: str, ok: bool, detail: str) -> None:
    insert(con, "audit", account=account, at=now(), actor=actor, action=action, ok=int(ok), detail=detail)


def current(con, account: str) -> list[dict]:
    """The latest version of each ticket."""
    rows = con.execute("SELECT record FROM tickets WHERE seq IN (SELECT max(seq) FROM tickets "
                       "WHERE account=? GROUP BY ticket_id) ORDER BY ticket_id DESC", (account,))
    return [json.loads(row["record"]) for row in rows]


def latest(con, account: str, ticket_id: int):
    return con.execute("SELECT updated_at, fingerprint FROM tickets WHERE account=? AND ticket_id=? "
                       "ORDER BY seq DESC LIMIT 1", (account, ticket_id)).fetchone()


def cursor(con, account: str) -> str:
    row = con.execute("SELECT cursor FROM cursors WHERE account=? ORDER BY seq DESC LIMIT 1", (account,)).fetchone()
    return row["cursor"] if row else ""


def runs(con, account: str, limit=20) -> list[dict]:
    rows = con.execute("SELECT seq, record FROM runs WHERE account=? ORDER BY seq DESC LIMIT ?", (account, limit))
    return [dict(json.loads(row["record"]), id=row["seq"]) for row in rows]


def trail(con, account: str, limit=50) -> list[dict]:
    return [dict(row) for row in con.execute(
        "SELECT at, actor, action, ok, detail FROM audit WHERE account=? ORDER BY seq DESC LIMIT ?", (account, limit))]
