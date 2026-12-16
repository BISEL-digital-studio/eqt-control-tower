from eqt.agents.tools import open_order_exposure
from eqt.data.db import connect, scalar
from eqt.data.xray import snapshot


def test_final_sale_snapshot(monkeypatch):
    monkeypatch.setenv("EQT_CONTACT_COST_USD", "4.50")
    with connect() as con:
        result = snapshot(con)
        rows = result["deals"]
        assert len(rows) == len({d["deal_id"] for d in rows}) == 3816
        assert all(d["sale_policy"] == "final_sale" for d in rows)
        assert result["matches"]
        bad = [d for d in rows if d["flagged"]]
        assert len(bad) == 3045
        assert sum(d["orders"] for d in bad) == 30502
        assert sum(d["pending"] for d in bad) == open_order_exposure(
            con, None, result["unit"])["open_orders"] == 5093
        assert round(sum(d["refunds"] for d in rows), 2) == scalar(
            con, "SELECT round(sum(refund_amount_usd),2) FROM orders WHERE sale_policy='final_sale'")
        monkeypatch.setenv("EQT_CONTACT_COST_USD", "0")
        assert not snapshot(con)["matches"]
