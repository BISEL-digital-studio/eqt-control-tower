# Dataset (not included)

The six CSV files of the MegaDeals case are confidential, so they are not in this repository.
Put them here before running anything:

```
dataset/
  merchants.csv
  deals.csv
  orders.csv
  cs_contacts.csv
  escalations.csv
  chatbot_sessions.csv
```

Use the files exactly as delivered with the assignment (unmodified). To keep them elsewhere,
set `EQT_DATASET_DIR` to that folder instead, in `.env` or the environment.

Then check them:

```bash
python scripts/check_dataset.py
```

Everything reads the data from here: the Control Tower, the replayed run, and the tests.
The test fixtures in `tests/fixtures/` are a deterministic 200-row slice of these files; the
test suite creates them automatically the first time it runs (`scripts/make_fixtures.py`).
`.gitignore` keeps every CSV in this folder and in `tests/fixtures/` out of git.
