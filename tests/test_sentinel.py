"""Detectors run on fixtures, emit valid signals, and every evidence id exists."""
import pytest

from eqt.data.db import query
from eqt.quality.standards import STANDARDS, check
from eqt.sentinel import DETECTORS, Signal, run_all

ID_TABLES = {"merchant_ids": ("merchants", "merchant_id"), "deal_ids": ("deals", "deal_id"),
             "order_ids": ("orders", "order_id"),
             "escalation_ids": ("escalations", "escalation_id")}


@pytest.mark.parametrize("name", sorted(DETECTORS))
def test_detector_emits_signals_with_evidence(con, name):
    signals = DETECTORS[name](con)
    assert signals, f"{name} found nothing on fixtures"
    for s in signals:
        assert isinstance(s, Signal) and s.type == name
        assert s.exposure_usd >= 0
        ev = s.evidence
        assert ev.metric and ev.sql
        assert ev.merchant_ids or ev.deal_ids or ev.order_ids or ev.escalation_ids


def test_evidence_ids_exist_in_data(con):
    """No detector may cite a row that is not in the data it read."""
    known = {k: {r["id"] for r in query(con, f"SELECT {c} AS id FROM {t}")}
             for k, (t, c) in ID_TABLES.items()}
    for s in run_all(con):
        for field, ids in known.items():
            missing = set(getattr(s.evidence, field)) - ids
            assert not missing, f"{s.type}/{s.scope} cites unknown {field}: {list(missing)[:3]}"


def test_signals_round_trip_json(con):
    for s in run_all(con):
        assert Signal.model_validate_json(s.model_dump_json()) == s


def test_every_signal_names_its_standard(con):
    for s in run_all(con):
        assert STANDARDS[s.standard_id].signal_type == s.type


def test_standard_check_narrows_to_scope(con):
    every = check(con, "STD-CATALOG-01")
    merchant = next(s.scope for s in run_all(con)
                    if s.type == "policy_misconfig" and s.scope != "platform")
    one = check(con, "STD-CATALOG-01", merchant)
    assert not one.passed and set(one.breaching_ids) <= set(every.breaching_ids)
