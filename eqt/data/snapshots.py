"""Dated, content-addressed copies of the dataset for outcome measurement.

A snapshot is a directory holding all six tables. A follow-up snapshot is a full
cumulative copy of the original: history may gain outcomes, never lose or rewrite
purchase facts. Registration is command line only, so no path arrives over HTTP.

`completeness.json` is the author's declaration of what a snapshot covers. It is
part of the hashed content. It is an attestation, not proof of delivery.

Dates. `order_date` is the purchase date and decides cohort membership.
`contact_date` and `escalation_date` are event dates. `redemption_date` is recorded
but not measured. The observation cut-off is the as-of date: no order, contact or
escalation is later. `covers.*.through` is how far the author says each table is
complete. `registered_at` and `evaluated_at` are audit times and never bound data.
The original dataset keeps its cut-off at its latest event date although some of
its redemption dates are later; new snapshots may not hold redemptions past theirs.

    python -m eqt.data.snapshots register DIR --as-of 2026-07-31 --by NAME
    python -m eqt.data.snapshots list
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from eqt.config import ROOT, dataset_dir
from eqt.data.db import BOOL_COLS, TABLES, connect, query

MARKER = "SYNTHETIC"  # written by the generator; a marked directory is never "original"
DECLARATION = "completeness.json"
POLICIES = ("final_sale", "refundable", "partial_refund", "bucks_only")  # dataset dictionary
REQUIRED = {"deals": ["merchant_id", "category", "sale_policy", "is_final_sale_misconfigured"],
            "orders": ["merchant_id", "deal_id", "order_date", "sale_policy",
                       "is_final_sale_misconfigured", "is_refunded"],
            "cs_contacts": ["order_id", "contact_date"],
            "escalations": ["contact_id", "order_id", "escalation_date"]}
KEYS = {"merchants": "merchant_id", "deals": "deal_id", "orders": "order_id",
        "cs_contacts": "contact_id", "escalations": "escalation_id",
        "chatbot_sessions": "session_id"}
REFERENCES = [("deals", "merchant_id", "merchants"), ("orders", "deal_id", "deals"),
              ("orders", "merchant_id", "merchants"), ("cs_contacts", "order_id", "orders"),
              ("escalations", "contact_id", "cs_contacts"), ("escalations", "order_id", "orders")]
# Columns of an existing row that a later snapshot must repeat exactly.
FIXED = {"merchants": [], "deals": ["merchant_id", "category"],
         "orders": ["merchant_id", "deal_id", "order_date", "order_amount_usd", "sale_policy",
                    "is_final_sale_misconfigured"],
         "cs_contacts": ["order_id", "contact_date"], "escalations": ["contact_id", "order_id"],
         "chatbot_sessions": []}
DATES = {"orders": "order_date", "cs_contacts": "contact_date", "escalations": "escalation_date"}


class SnapshotError(ValueError):
    pass


def resolve_path(raw: str | Path) -> Path:
    path = Path(raw)
    return (path if path.is_absolute() else ROOT / path).resolve()


def digest(directory: Path) -> str:
    """SHA-256 over the six tables, the synthetic marker and the declaration, in a fixed order."""
    total = hashlib.sha256()
    for name in [f"{t}.csv" for t in TABLES] + [MARKER, DECLARATION]:
        path = Path(directory) / name
        if path.is_symlink():
            raise SnapshotError(f"{name} must not be a link")
        if not path.is_file():
            if name in (MARKER, DECLARATION):
                continue
            raise SnapshotError(f"Snapshot is missing {name}")
        content = path.read_bytes()
        total.update(f"{name}\0{len(content)}\0".encode() + content)
    return total.hexdigest()


def load(directory: Path, expected: str | None = None) -> duckdb.DuckDBPyConnection:
    """Load a snapshot. With `expected`, refuse content that changed since registration."""
    before = digest(directory)
    if expected and before != expected:
        raise SnapshotError("Snapshot content no longer matches its registered digest")
    try:
        con = connect(directory)
    except duckdb.Error as exc:
        raise SnapshotError("Snapshot tables cannot be read with the expected types") from exc
    if digest(directory) != before:
        raise SnapshotError("Snapshot changed while it was being read")
    return con


def latest_date(con) -> date:
    return max(con.execute(f"SELECT max({column}) FROM {table}").fetchone()[0]
               for table, column in DATES.items())


def temporal(con) -> dict:
    """The baseline's dates, stored with a specification so none is read as another."""
    cutoff = latest_date(con)
    after = con.execute("SELECT count(*) FROM orders WHERE TRY_CAST(redemption_date AS DATE) > ?",
                        [cutoff]).fetchone()[0]
    return dict(cohort_date="order_date", event_dates=["contact_date", "escalation_date"],
                baseline_cutoff=cutoff.isoformat(), redemption_dates_after_cutoff=after)


def _count(con, sql: str) -> int:
    return con.execute(f"SELECT count(*) FROM ({sql})").fetchone()[0]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SnapshotError(message)


def declaration(directory: Path) -> dict | None:
    """The completeness declaration, or None when the snapshot makes none."""
    path = Path(directory) / DECLARATION
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text())
        _require(raw["schema"] == 1 and raw["data"] in ("synthetic", "source"), "unsupported")
        _require(isinstance(raw["series"], str) and 0 < len(raw["series"]) <= 120, "series")
        _require(raw["follows"] is None or isinstance(raw["follows"], str), "follows")
        date.fromisoformat(raw["observed_on"])
        covers = raw["covers"]
        for table in ("orders", "cs_contacts"):
            _require(date.fromisoformat(covers[table]["from"])
                     <= date.fromisoformat(covers[table]["through"]), "window")
        date.fromisoformat(covers["refunds"]["through"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SnapshotError("The completeness declaration is invalid") from exc
    return raw


def check_declaration(con, stated: dict, as_of: date, origin: str) -> None:
    """A declaration may not contradict the rows, the as-of date or the declared origin."""
    _require((stated["data"] == "synthetic") == (origin == "synthetic"),
             "The completeness declaration and the origin disagree on provenance")
    observed, covers = date.fromisoformat(stated["observed_on"]), stated["covers"]
    _require(observed <= as_of, "The declaration was observed after the as-of date")
    for table in ("orders", "cs_contacts", "refunds"):
        _require(date.fromisoformat(covers[table]["through"]) <= observed,
                 f"The declaration covers {table} beyond its observation date")
    for table, column in (("orders", "order_date"), ("cs_contacts", "contact_date")):
        first, last = con.execute(f"SELECT min({column}), max({column}) FROM {table}").fetchone()
        _require(date.fromisoformat(covers[table]["from"]) <= first
                 and last <= date.fromisoformat(covers[table]["through"]),
                 f"{table} holds rows outside the declared coverage")


def lineage(row: dict, known: list[dict]) -> list[str]:
    """Digests this snapshot follows, newest first. Each link is one series, cumulative."""
    rows = {r["id"]: r for r in known}
    path = resolve_path(row["path"])
    stated, found = declaration(path), []
    while stated and stated["follows"]:
        previous = rows.get(stated["follows"])
        _require(previous is not None, "The snapshot it follows is not registered")
        _require(previous["id"] not in found + [row["id"]], "The snapshot lineage loops")
        older_path = resolve_path(previous["path"])
        _require(digest(older_path) == previous["id"], "An earlier snapshot in the series changed")
        older = declaration(older_path)
        _require(older is not None and older["series"] == stated["series"],
                 "A snapshot can only follow one from the same series")
        _require(older["observed_on"] <= stated["observed_on"],
                 "A snapshot cannot follow a later observation")
        con = load(path, digest(path))
        try:
            validate_history(older_path, con)
        finally:
            con.close()
        found.append(previous["id"])
        path, stated = older_path, older
    return found


def validate_tables(con) -> None:
    """Unique ids, valid and agreeing references, and no blank or unrecognised values."""
    for table, columns in REQUIRED.items():
        for column in columns:
            _require(not _count(con, f"SELECT 1 FROM {table} WHERE {column} IS NULL "
                                     f"OR trim(CAST({column} AS VARCHAR)) = ''"),
                     f"{table}.{column} has blank values")
    allowed = ",".join(f"'{p}'" for p in POLICIES)
    for table in ("deals", "orders"):
        _require(not _count(con, f"SELECT 1 FROM {table} WHERE sale_policy NOT IN ({allowed})"),
                 f"{table}.sale_policy has unrecognised values")
    for table, column in DATES.items():
        kind = con.execute(f"SELECT typeof({column}) FROM {table} LIMIT 1").fetchone()
        _require(kind is None or kind[0] == "DATE", f"{table}.{column} has invalid dates")
    for table, key in KEYS.items():
        _require(not _count(con, f"SELECT 1 FROM {table} WHERE {key} IS NULL"),
                 f"{table} has rows without {key}")
        _require(not _count(con, f"SELECT {key} FROM {table} GROUP BY 1 HAVING count(*) > 1"),
                 f"{table} has duplicate {key}")
    for table, column, parent in REFERENCES:
        orphans = (f"SELECT 1 FROM {table} c LEFT JOIN {parent} p ON p.{column} = c.{column} "
                   f"WHERE p.{column} IS NULL")
        _require(not _count(con, orphans), f"{table}.{column} refers to a missing {parent} row")
    _require(not _count(con, "SELECT 1 FROM orders o JOIN deals d USING (deal_id) "
                             "WHERE o.merchant_id <> d.merchant_id"),
             "orders name a different merchant than their deal")
    for column, label in (("merchant_id", "merchant"), ("customer_id", "customer"),
                          ("deal_id", "deal")):
        _require(not _count(con, "SELECT 1 FROM cs_contacts c JOIN orders o USING (order_id) "
                                 f"WHERE c.{column} IS DISTINCT FROM o.{column}"),
                 f"cs_contacts name a different {label} than their order")
    _require(not _count(con, "SELECT 1 FROM cs_contacts c JOIN orders o USING (order_id) "
                             "WHERE c.contact_date < o.order_date"),
             "cs_contacts hold a contact dated before its order")
    _require(not _count(con, "SELECT 1 FROM escalations e JOIN cs_contacts c USING (contact_id) "
                             "WHERE e.order_id IS DISTINCT FROM c.order_id"),
             "escalations name a different order than their contact")
    _require(not _count(con, "SELECT 1 FROM escalations e JOIN cs_contacts c USING (contact_id) "
                             "WHERE e.escalation_date < c.contact_date"),
             "escalations hold an escalation dated before its contact")
    # An empty redemption date is legitimate for a voucher that was not redeemed.
    day = "TRY_CAST(redemption_date AS DATE)"
    _require(not _count(con, "SELECT 1 FROM orders WHERE "
                             f"(redemption_date IS NOT NULL AND {day} IS NULL) "
                             f"OR is_redeemed IS DISTINCT FROM (redemption_date IS NOT NULL) "
                             f"OR {day} < order_date"),
             "orders have an inconsistent redemption flag or date")


def validate_history(base_dir: Path, follow_con) -> None:
    """`follow_con` must contain the original snapshot unchanged in every identifying fact."""
    follow_con.execute("ATTACH ':memory:' AS base")
    for table in TABLES:
        types = ", ".join(f"'{c}': 'BOOLEAN'" for c in BOOL_COLS.get(table, ()))
        follow_con.execute(
            f"CREATE TABLE base.{table} AS SELECT * FROM "
            f"read_csv('{(base_dir / f'{table}.csv').as_posix()}', header=true, sample_size=-1"
            + (f", types={{{types}}})" if types else ")"))
    try:
        for table, key in KEYS.items():
            shape = lambda name: [(r["column_name"], r["column_type"])
                                  for r in query(follow_con, f"DESCRIBE {name}.{table}")]
            _require(shape("main") == shape("base"),
                     f"{table} columns or types differ from the original schema")
            _require(not _count(follow_con, f"SELECT {key} FROM base.{table} EXCEPT "
                                            f"SELECT {key} FROM main.{table}"),
                     f"{table} dropped rows that exist in the original")
            for column in FIXED[table]:
                changed = (f"SELECT 1 FROM base.{table} b JOIN main.{table} f USING ({key}) "
                           f"WHERE f.{column} IS DISTINCT FROM b.{column}")
                _require(not _count(follow_con, changed), f"{table}.{column} was rewritten")
        _require(not _count(follow_con,
                            "SELECT 1 FROM base.orders b JOIN main.orders f USING (order_id) "
                            "WHERE b.is_refunded AND NOT f.is_refunded"),
                 "orders lost a recorded refund")
        # Cumulative means additions happen after what was already observed.
        for table in ("orders", "cs_contacts"):
            key, column = KEYS[table], DATES[table]
            backdated = (f"SELECT 1 FROM main.{table} f WHERE f.{key} NOT IN "
                         f"(SELECT {key} FROM base.{table}) AND f.{column} <= "
                         f"(SELECT max({column}) FROM base.{table})")
            _require(not _count(follow_con, backdated), f"{table} has backdated new rows")
    except duckdb.Error as exc:
        raise SnapshotError("Snapshot values do not match the original column types") from exc
    finally:
        follow_con.execute("DETACH base")


def validate(directory: Path, as_of: date, expected: str | None = None):
    """Full check against the original dataset. Returns the connection that was checked."""
    original = resolve_path(dataset_dir())
    con = load(directory, expected)
    try:
        if Path(directory).resolve() != original:
            validate_history(original, con)
        validate_tables(con)
        if Path(directory).resolve() != original:
            _require(not con.execute("SELECT count(*) FROM orders WHERE redemption_date > ?",
                                     [as_of]).fetchone()[0],
                     "orders hold a redemption dated after the as-of date")
    except duckdb.Error as exc:
        raise SnapshotError("Snapshot schema differs from the original tables") from exc
    _require(latest_date(con) <= as_of, "Snapshot holds rows dated after its as-of date")
    return con


def manifest(directory: str | Path, as_of: date, origin: str, registered_by: str) -> dict:
    """Validate a directory and describe it. The digest is its identity."""
    path = resolve_path(directory)
    _require(path.is_dir(), "Snapshot directory not found")
    _require(origin in ("original", "synthetic"), "Origin must be original or synthetic")
    _require(bool(registered_by.strip()), "Name who registers the snapshot")
    _require(not (origin == "original" and (path / MARKER).exists()),
             "This directory is marked synthetic and cannot be registered as original")
    _require(origin != "original" or path == resolve_path(dataset_dir()),
             "Only the configured dataset directory can be registered as original")
    _require(as_of <= datetime.now(timezone.utc).date(), "The as-of date is in the future")
    identity = digest(path)
    con = validate(path, as_of, identity)
    stated = declaration(path)
    if stated:
        check_declaration(con, stated, as_of, origin)
    stored = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
    return dict(id=identity, as_of=as_of.isoformat(), origin=origin, path=str(stored),
                registered_by=registered_by.strip(),
                registered_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat())


def main(argv: list[str] | None = None) -> None:
    from eqt.quality import outcome_store
    from eqt.quality.action_store import transaction
    from eqt.quality.actions import Conflict

    ap = argparse.ArgumentParser(prog="eqt.data.snapshots")
    sub = ap.add_subparsers(dest="command", required=True)
    add = sub.add_parser("register")
    add.add_argument("directory")
    add.add_argument("--as-of", required=True, type=date.fromisoformat)
    add.add_argument("--by", required=True)
    add.add_argument("--origin", choices=["original", "synthetic"], default="synthetic")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    try:
        if a.command == "register":
            row = manifest(a.directory, a.as_of, a.origin, a.by)
            with transaction(write=True) as con:
                outcome_store.register(con, row)
            print(f"registered {row['origin']} snapshot {row['id']} as of {row['as_of']}")
            return
        with transaction() as con:
            for row in outcome_store.snapshots(con):
                print(row["id"], row["origin"], row["as_of"], row["registered_by"])
    except (SnapshotError, Conflict) as exc:
        raise SystemExit(f"Not registered: {exc}") from exc


if __name__ == "__main__":
    main()
