"""Check that the six case CSVs are in place and load: python scripts/check_dataset.py

The dataset is not part of this repository. Copy merchants.csv, deals.csv, orders.csv,
cs_contacts.csv, escalations.csv and chatbot_sessions.csv into dataset/, or set
EQT_DATASET_DIR to the folder that holds them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eqt.config import dataset_dir  # noqa: E402
from eqt.data.db import TABLES, connect, scalar  # noqa: E402

# Row counts of the case dataset as delivered; a different count is reported, not refused.
EXPECTED = {"merchants": 2000, "deals": 5000, "orders": 50000, "cs_contacts": 35000,
            "escalations": 3000, "chatbot_sessions": 15000}

try:
    con = connect()
except FileNotFoundError as e:
    raise SystemExit(str(e))
print(f"Dataset: {dataset_dir()}")
ok = True
for t in TABLES:
    n = scalar(con, f"SELECT count(*) FROM {t}")
    flag = "ok" if n == EXPECTED[t] else f"expected {EXPECTED[t]:,}"
    ok &= n == EXPECTED[t]
    print(f"  {t:<17} {n:>7,} rows  {flag}")
print("Ready." if ok else "Loaded, but row counts differ from the case dataset; results will differ from the deck.")
