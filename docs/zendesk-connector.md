# CP10: Zendesk helpdesk connector

EQT reads support tickets from Zendesk, links those that name a deal or order it knows, shows
them on the merchant case, and lets a person draft a follow-up task from the unsolved ones.

## Why Zendesk

The case brief is about customers contacting support because problems are not caught early.
The CSVs hold past contacts only. A helpdesk is where the current ones arrive. Zendesk has a
documented OAuth client credentials grant, a cursor-based ticket export built for
synchronisation, and a free 14-day trial to test against. Jira and GitHub Issues would mostly
receive tasks rather than supply evidence. Gmail would mean reading merchant mail. EQT has no
partnership or existing account with any of them.

## Set up

1. Start a Zendesk trial or use a sandbox. You must be an admin.
2. Admin Center > Apps and integrations > APIs > OAuth clients > add a client, kind
   **Confidential**. Copy the identifier and the secret (shown once).
3. In `.env` next to this file (never committed):

       EQT_ZENDESK_SUBDOMAIN=yourcompany
       EQT_ZENDESK_CLIENT_ID=...
       EQT_ZENDESK_CLIENT_SECRET=...
       EQT_ZENDESK_MODE=test

4. Optional, writes 5 synthetic tickets to the **test** account:

       python scripts/seed_zendesk_test_tickets.py            # preview
       python scripts/seed_zendesk_test_tickets.py --confirm  # create

5. `python scripts/demo_workspace.py --port 8012`, then open http://127.0.0.1:8012.

## Demo

1. As Alex, open **Integrations**: **Test connection**, then **Sync now**. Zendesk withholds the
   most recent minute, so wait a little after seeding.
2. Start the walkthrough, approve as Dana, load the merchant's reply as Alex.
3. On the demo case, open **Customer tickets from the helpdesk**: tickets on deals still Final
   Sale are marked. Press **Draft a follow-up task**.
4. As Alex, open the task from My workspace and **Request approval**. As Dana, **Approve task**.
5. Back in **Integrations**, show the history, the refused tickets and the audit trail.

## Rules

| Topic | Rule |
| --- | --- |
| Modes | Unconfigured, test or live. The mode is declared in settings; EQT cannot detect it. |
| Access | Scope `tickets:read`. Only the seed script asks for `tickets:write`. |
| Matching | A deal or order ID in a configured custom field, external ID, tag, subject or description. Unknown IDs are not matched; conflicting ones are rejected. |
| Kept | Ticket number, dates, status, priority, channel, redacted subject, matched IDs. No requester, email or message body. |
| Duplicates | One current version per ticket; identical or older versions are ignored. |
| Failures | Retries with backoff on timeouts and 5xx; obeys `Retry-After` up to 65 s; saved pages are kept and the next run resumes. |
| Storage | `data/integrations/helpdesk.sqlite3`, append-only, separate from case records. |

## Limits

- Checked against one real Zendesk test account on 2026-12-14: sign-in, two synchronisations and
  one ticket with no EQT ID, correctly left unmatched. Matching a real ticket to a deal has only
  been tested against a local stand-in built from the official documentation.
- Manual synchronisation only; no webhook or schedule. At most 4,500 tickets per run.
- Ticket comments after the first message are not read.
- Redaction removes email addresses and long numbers from subjects, not personal names.
- Sign-in (CP11) is local and served over plain HTTP. Do not expose the server beyond this
  computer, and do not connect a live account holding real customer data.
- No AI is used for matching. Gemini is not called by this connector.
