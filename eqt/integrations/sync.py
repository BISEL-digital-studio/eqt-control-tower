"""One synchronisation: fetch a page, validate, map, append, then move the cursor."""
from __future__ import annotations

import json
import threading
import time

from eqt.integrations import mapping, store
from eqt.integrations.zendesk import Client, ZendeskError

LOCK = threading.Lock()  # one synchronisation at a time in this process
MAX_PAGES = 9  # the export allows ten requests a minute
COUNTS = ("fetched", "new", "updated", "unchanged", "matched", "unmatched", "rejected", "removed")


class Busy(Exception):
    pass


def test(client: Client, actor: str) -> dict:
    """Signs in and reads from the same endpoint a synchronisation uses."""
    account = client.cfg.account
    try:
        client.authenticate()
        client.export_page(start_time=int(time.time()) - 3600, per_page=1)
        ok, detail = True, "Signed in and read the ticket export."
    except ZendeskError as err:
        ok, detail = False, str(err)
    with store.transaction(write=True) as con:
        store.audit(con, account, actor, "Connection test", ok, detail)
    return dict(ok=ok, detail=detail)


def _apply(con, account: str, records: list[dict], counts: dict, run_at: str) -> None:
    for record in records:
        counts["fetched"] += 1
        outcome = record["outcome"]
        counts["matched" if outcome == "mapped" else outcome] += 1
        if not record["ticket_id"]:
            continue  # nothing to identify it by: counted in the run only
        previous = store.latest(con, account, record["ticket_id"])
        mark = mapping.fingerprint(record)
        if previous and (previous["fingerprint"] == mark
                         or record["updated_at"] and record["updated_at"] < previous["updated_at"]):
            counts["unchanged"] += 1  # seen already, or older than what is held
            continue
        counts["updated" if previous else "new"] += 1
        store.insert(con, "tickets", account=account, ticket_id=record["ticket_id"],
                     updated_at=record["updated_at"], fingerprint=mark,
                     record=json.dumps(dict(record, imported_at=run_at)))


def run(client: Client, actor: str) -> dict:
    cfg, account = client.cfg, client.cfg.account
    if not LOCK.acquire(blocking=False):
        raise Busy("A synchronisation is already running.")
    try:
        started, counts = store.now(), dict.fromkeys(COUNTS, 0)
        pages, status, error, more = 0, "ok", "", False
        try:
            known = mapping.reference()
            with store.transaction() as con:
                position = store.cursor(con, account)
            since = int(time.time()) - cfg.lookback_days * 86400
            while True:
                page = client.export_page(cursor=position, start_time=since)
                records = [mapping.normalise(t, cfg, known) for t in page["tickets"]]
                # The page and its cursor are saved together: a failure resumes from here.
                with store.transaction(write=True) as con:
                    _apply(con, account, records, counts, started)
                    if page["after_cursor"]:
                        position = page["after_cursor"]
                        store.insert(con, "cursors", account=account, cursor=position)
                pages += 1
                if page["end_of_stream"]:
                    break
                if pages >= MAX_PAGES:
                    status, more = "partial", True
                    break
        except ZendeskError as err:
            status, error = "partial" if pages else "failed", str(err)
        record = dict(started_at=started, finished_at=store.now(), actor=actor, mode=cfg.mode, status=status,
                      error=error, more=more, pages=pages, retries=client.retries, **counts)
        with store.transaction(write=True) as con:
            record["id"] = store.insert(con, "runs", account=account, record=json.dumps(record))
            summary = (f"{counts['fetched']} read, {counts['new']} new, {counts['updated']} updated, "
                       f"{counts['unchanged']} unchanged." + (f" {error}" if error else ""))
            store.audit(con, account, actor, "Synchronisation", status != "failed", summary)
        return record
    finally:
        LOCK.release()
