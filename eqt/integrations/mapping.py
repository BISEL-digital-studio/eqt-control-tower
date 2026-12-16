"""Turns a Zendesk ticket into an EQT record, or says why it cannot.

Deterministic: a ticket belongs to a deal only when it names a deal or order ID that
exists in the EQT data. Nothing is guessed from wording, names or similarity.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

from eqt.data import connect, query

STATUSES = ("new", "open", "pending", "hold", "solved", "closed", "deleted")
UNSOLVED = ("new", "open", "pending", "hold")
PATTERNS = {"deal": re.compile(r"(?<![A-Z0-9])D-[0-9A-F]{8}(?![0-9A-Z])", re.I),
            "order": re.compile(r"(?<![A-Z0-9])O-[0-9A-F]{10}(?![0-9A-Z])", re.I),
            "merchant": re.compile(r"(?<![A-Z0-9])M-[0-9A-F]{8}(?![0-9A-Z])", re.I)}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
NUMBER = re.compile(r"(?<![\w-])\+?\d[\d ().-]{7,}\d(?![\w-])")
KEYWORDS = re.compile(r"final[ -]?sale|non[ -]?refundable|refund", re.I)
SYNTHETIC_TAG = "eqt_synthetic"


def reference() -> dict:
    """The IDs EQT knows. Read once per synchronisation."""
    con = connect()
    deals = {r["deal_id"]: r["merchant_id"] for r in query(con, "SELECT deal_id, merchant_id FROM deals")}
    orders = {r["order_id"]: r["deal_id"] for r in query(con, "SELECT order_id, deal_id FROM orders")}
    return dict(deals=deals, orders=orders)


def redact(text: str) -> str:
    return NUMBER.sub("[number]", EMAIL.sub("[email]", text))


def _stamp(value) -> str:
    """The same instant written the same way, or an empty string."""
    if not isinstance(value, str):
        return ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return parsed.isoformat() if parsed.tzinfo else ""


def _found(ticket: dict, cfg) -> dict:
    """Every ID the ticket names, and where it named it."""
    found = {kind: {} for kind in PATTERNS}

    def scan(text, place):
        if isinstance(text, str):
            for kind, pattern in PATTERNS.items():
                for match in pattern.findall(text):
                    found[kind].setdefault(match.upper(), place)

    wanted = {v for v in (cfg.deal_field, cfg.order_field) if v}
    for item in ticket.get("custom_fields") or []:
        if isinstance(item, dict) and str(item.get("id")) in wanted:
            scan(item.get("value"), "custom field")
    scan(ticket.get("external_id"), "external ID")
    for tag in ticket.get("tags") or []:
        if isinstance(tag, str):
            scan(tag.removeprefix("deal_").removeprefix("order_"), "tag")
    scan(ticket.get("subject"), "subject")
    scan(ticket.get("description"), "description")
    return found


def normalise(ticket, cfg, known: dict) -> dict:
    """outcome is mapped, unmatched, rejected or removed."""
    if not isinstance(ticket, dict) or type(ticket.get("id")) is not int or ticket["id"] < 1:
        return dict(outcome="rejected", ticket_id=0, updated_at="", reason="The record has no ticket ID.")
    base = dict(ticket_id=ticket["id"], updated_at=_stamp(ticket.get("updated_at")))
    reject = lambda reason: dict(base, outcome="rejected", reason=reason)
    created, status = _stamp(ticket.get("created_at")), ticket.get("status")
    if status == "deleted":
        return dict(base, outcome="removed", reason="Deleted in Zendesk.")
    missing = [n for n, v in (("created_at", created), ("updated_at", base["updated_at"]), ("status", status)) if not v]
    if missing:
        return reject(f"Required field missing or unreadable: {', '.join(missing)}.")
    if status not in STATUSES:
        return reject("Unknown ticket status.")

    found = _found(ticket, cfg)
    deals = {d: place for d, place in found["deal"].items() if d in known["deals"]}
    orders = {o: place for o, place in found["order"].items() if o in known["orders"]}
    unknown = sorted([d for d in found["deal"] if d not in deals] + [o for o in found["order"] if o not in orders])
    if not deals and not orders:
        reason = (f"Names IDs that are not in the EQT data: {', '.join(unknown[:5])}." if unknown
                  else "No EQT deal or order ID in the ticket.")
        return dict(base, outcome="unmatched", reason=reason)
    from_orders = {known["orders"][o] for o in orders}
    if deals and from_orders and not from_orders & set(deals):
        return reject(f"Conflicting references: {', '.join(sorted(orders))} does not belong to "
                      f"{', '.join(sorted(deals))}.")
    deal_ids = sorted(set(deals) | from_orders)
    merchants = {known["deals"][d] for d in deal_ids}
    if len(merchants) > 1:
        return reject("Conflicting references: the IDs belong to different merchants.")
    merchant = merchants.pop()
    if found["merchant"] and merchant not in found["merchant"]:
        return reject("Conflicting references: the merchant ID does not own the deal named.")

    subject = ticket.get("subject") if isinstance(ticket.get("subject"), str) else ""
    text = f"{subject}\n{ticket.get('description') or ''}"
    via = ticket.get("via") if isinstance(ticket.get("via"), dict) else {}
    priority = ticket.get("priority")
    # Data minimisation: no requester, agent, email address or message body is kept.
    record = dict(
        created_at=created, status=status, priority=priority if isinstance(priority, str) else "",
        channel=str(via.get("channel") or "")[:30], subject=redact(" ".join(subject.split()))[:120],
        deal_ids=deal_ids, order_ids=sorted(orders), merchant_id=merchant,
        matched_by=sorted(set(deals.values()) | set(orders.values())),
        unknown_ids=unknown[:5], mentions_refund=bool(KEYWORDS.search(text)),
        synthetic=SYNTHETIC_TAG in (ticket.get("tags") or []),
        url=f"https://{cfg.subdomain}.zendesk.com/agent/tickets/{ticket['id']}")
    return dict(base, outcome="mapped", reason="", **record)


def fingerprint(record: dict) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
