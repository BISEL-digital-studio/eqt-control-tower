# EQT demonstration script

One case, from detection to a measured result. About ten minutes, all in the browser.
Everything is synthetic and local. Nothing is sent to anyone.

## Sign in (CP11)

Create the accounts once. Passwords are generated and printed only then:

```bash
python scripts/users.py demo   # alex, dana, rita
```

There is no user picker. Where a step below says **Switch to …**, use **Sign out** and sign in as
that person. After the merchant's reply, Alex now presses **Submit for approval** before Dana
approves. Accounts live in `data/auth/` and survive a new demo workspace.

## Open a fresh demo

```bash
python scripts/demo_workspace.py
```

Open <http://127.0.0.1:8010>. Each run starts an empty workspace under `~/.eqt-demo/`.
Earlier ones are kept; `--reopen <folder>` returns to one. Your saved cases are not used.

You never type a name. Actions are recorded under the signed-in account.
**My workspace** is the first screen: what needs you, a briefing on the case, what colleagues
have open and what you have finished. The case page shows **Case progress**: five numbered
steps. Select any step to read its objective, evidence, questions and handover. Your action,
when you have one, is inside the current step. **Company overview** is the same for everyone.
After an action, the card says what was recorded, who is next and whether the case is
resolved, and offers **Switch to …** so you can follow the work.

| Simulated user | Does |
|---|---|
| Dana, Operations Manager | Approves the case decision and the correction task; watches outcomes |
| Alex, Quality Analyst | Reads the merchant's reply, records the correction, sets up the measurement |
| Rita, Quality Reviewer | Verifies the correction |

| # | As | Do | Say |
|---|---|---|---|
| 1 | Dana | My workspace, **Start walkthrough** | "Each person lands on their own work." |
| 2 | Dana | Read the briefing, then **Open task** | "What happened, why it matters, what EQT calculated and what an AI interpreted." |
| 3 | Dana | **Approve and send first email** | "Nothing goes out without a person's decision." |
| 4 | Alex | **Switch to Alex**, **Load simulated reply** | "The merchant reports five fixed and holds three." |
| 5 | Dana | **Switch to Dana**, **Approve correction task** | "The work is approved before anyone records it." |
| 6 | Alex | **Switch to Alex**, add evidence, **Record correction** | "Alex has nothing else to do, and the case is not resolved." |
| 7 | Alex | In **Team activity**, add the note *@Rita the content ticket has both views* | "Internal notes never reach the merchant." |
| 8 | Rita | Select Rita, open **My workspace**, **Open task** | "The task, its deadline and the note are waiting." |
| 9 | Rita | Write what was checked, **Verify correction** | "A second person verifies. Three deals are still open." |
| 10 | Alex | **Switch to Alex**, **Set up the measurement**, **Set up measurement**: policy *Refundable*, describe the change, **Register measurement** | "What is measured is locked before any result exists." |
| 11 | Alex | **Run the follow-up**, scenario *Improved*, **Run synthetic follow-up** | "These later orders are invented. This shows the method." |
| 12 | Dana | Select Dana, open **My workspace**, then **Company overview** | "Outcome, what each person did, and what is still open." |
| 13 | Dana | **Merchant Operations** | "The same exchange, read from the same record." |

**Start over** is under **Demo controls**.

### Showing a returned correction

At step 9, as Rita, write what is missing and use **Fail verification**. Then:

1. Alex: step 4 is *Blocked*. Say what will change, **Reopen the correction**.
2. Dana: **Approve correction task** again. It is a new attempt.
3. Alex: **Record correction** with the new evidence.
4. Rita: **Verify correction**, and continue from step 10.

To show a rejection, use a fresh copy and have Dana select **Reject**: steps 4 and 5 are
*Blocked* and the case is not resolved.

## What to say if asked

- **Is that a real improvement?** No. The follow-up data is invented, and the screen says so.
  *Unchanged* and *Worsened* are available and report accordingly. Use a fresh workspace per
  scenario: two different results for one correction are shown as conflicting.
- **Did it cause the change?** The method compares with unchanged deals. It does not establish cause.
- **Why is the case still "Partly corrected"?** Three deals are still Final Sale.
- **Why does Merchant Health call this merchant healthy?** The health score counts refunds,
  contacts and escalations. Catalog flags carry no points in it.
- **Is this connected to real systems?** Only as a read-only Zendesk test account, if configured.
  There is no live email transport or catalog write. Sign-in is local to this computer and the
  server checks the signed-in account's role on every change. There is no password reset screen.
- **Why does the manager approve twice?** The existing rules require an operations lead for
  both the case decision and the correction task.
