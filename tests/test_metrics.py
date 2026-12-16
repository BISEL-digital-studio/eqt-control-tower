from eqt.data import metrics


def test_true_fcr_never_exceeds_reported(con):
    f = metrics.fcr(con)
    assert 0 <= f["true_fcr"] <= f["reported_fcr"] <= 1


def test_baseline_rates_are_rates(con):
    b = metrics.baseline(con)
    for k in ("refund_rate", "redemption_rate", "escalation_repeat_share"):
        assert 0 <= b[k] <= 1
