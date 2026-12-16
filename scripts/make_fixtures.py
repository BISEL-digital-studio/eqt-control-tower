"""Write tests/fixtures/: a foreign-key-consistent slice of at most 200 rows per table.

Seeded from 200 escalations, so every fixture escalation has its contact, order,
deal and merchant. Critical-and-active merchants are topped up so merchant_drift
fires on the fixtures too. Deterministic: same input CSVs, same fixtures.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eqt.config import ROOT  # noqa: E402
from eqt.data import connect  # noqa: E402

OUT = ROOT / "tests" / "fixtures"
N = 200

con = connect()
con.execute(f"""
CREATE TEMP TABLE f_esc AS SELECT * FROM escalations ORDER BY hash(escalation_id) LIMIT {N};
CREATE TEMP TABLE f_con AS SELECT * FROM cs_contacts
  WHERE contact_id IN (SELECT contact_id FROM f_esc) ORDER BY contact_id LIMIT {N};
CREATE TEMP TABLE f_ord AS SELECT * FROM orders
  WHERE order_id IN (SELECT order_id FROM f_con) ORDER BY order_id LIMIT {N};
CREATE TEMP TABLE f_deal AS SELECT * FROM deals
  WHERE deal_id IN (SELECT deal_id FROM f_ord) ORDER BY deal_id LIMIT {N};
CREATE TEMP TABLE f_mer AS
  SELECT * FROM merchants WHERE merchant_id IN (SELECT merchant_id FROM f_ord)
  UNION
  (SELECT * FROM merchants WHERE quality_trajectory = 'critical' AND status = 'active'
   ORDER BY merchant_id LIMIT 10);
CREATE TEMP TABLE f_bot AS SELECT * FROM chatbot_sessions ORDER BY hash(session_id) LIMIT {N};
""")
OUT.mkdir(parents=True, exist_ok=True)
for src, name in [("f_mer", "merchants"), ("f_deal", "deals"), ("f_ord", "orders"),
                  ("f_con", "cs_contacts"), ("f_esc", "escalations"),
                  ("f_bot", "chatbot_sessions")]:
    rows = con.execute(f"SELECT count(*) FROM {src}").fetchone()[0]
    con.execute(f"COPY (SELECT * FROM {src} ORDER BY 1 LIMIT {N}) TO "
                f"'{(OUT / name).as_posix()}.csv' (HEADER, DELIMITER ',')")
    print(name, min(rows, N))
