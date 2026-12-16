"""Create a few synthetic tickets in a Zendesk TEST account, so a demo has something to read.

    python scripts/seed_zendesk_test_tickets.py             shows what would be created
    python scripts/seed_zendesk_test_tickets.py --confirm   creates them

This is the only part of EQT that writes to Zendesk. It runs only when you run it, only
with EQT_ZENDESK_MODE=test, and asks for tickets:write for this run alone. Ticket
comments are private and tagged eqt_synthetic. Running it twice creates nothing new.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eqt.integrations.zendesk import Client, ZendeskError, config  # noqa: E402

# Deals of the demo case: three the merchant holds back and one it reports changed.
TICKETS = [
    ("1", "Refund refused, Final Sale was not shown at checkout", "D-807D37BA",
     "I bought D-807D37BA and was told it cannot be refunded. The page did not say Final Sale."),
    ("2", "Charged but cannot cancel my booking", "D-98DB8DA2",
     "Trying to cancel the voucher for D-98DB8DA2. The agent says it is non-refundable."),
    ("3", "Still shows non-refundable today", "D-FA100F23",
     "The offer D-FA100F23 still says Final Sale when I open it."),
    ("4", "Question about a refund on my voucher", "D-06CD6682",
     "Can I get a refund for D-06CD6682?"),
    ("5", "Where is my confirmation email?", "",
     "I did not receive anything after paying. (No deal ID: EQT should not match this one.)"),
]


def main() -> None:
    ap = argparse.ArgumentParser(prog="seed_zendesk_test_tickets")
    ap.add_argument("--confirm", action="store_true", help="create the tickets in Zendesk")
    args = ap.parse_args()
    cfg = config()
    if not cfg.configured:
        raise SystemExit(f"Zendesk is not configured. Missing: {', '.join(cfg.missing) or cfg.problems}")
    if cfg.mode != "test":
        raise SystemExit("Refusing: synthetic tickets are only created when EQT_ZENDESK_MODE=test.")
    print(f"Target: https://{cfg.subdomain}.zendesk.com ({len(TICKETS)} synthetic tickets)")
    for number, subject, deal, _ in TICKETS:
        print(f"  eqt-seed-{number}  {deal or 'no deal'}  {subject}")
    if not args.confirm:
        print("Nothing was sent. Add --confirm to create them.")
        return
    try:
        client = Client(cfg, scope="tickets:read tickets:write")
        for number, subject, deal, body in TICKETS:
            external = f"eqt-seed-{number}"
            if client.request("GET", "/api/v2/tickets", {"external_id": external}).get("tickets"):
                print(f"{external}: already there")
                continue
            made = client.request("POST", "/api/v2/tickets", body={"ticket": {
                "subject": f"[Synthetic test] {subject}", "external_id": external,
                "tags": ["eqt_synthetic"] + ([f"deal_{deal.lower()}"] if deal else []),
                "comment": {"body": f"SYNTHETIC TEST DATA, not a real customer. {body}", "public": False}}})
            print(f"{external}: created ticket #{made['ticket']['id']}")
    except (ZendeskError, KeyError, TypeError) as exc:
        raise SystemExit(f"Stopped: {exc}")


if __name__ == "__main__":
    main()
