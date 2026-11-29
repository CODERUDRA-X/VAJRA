import numpy as np
import pandas as pd
import pytest

from app.services.payment_metrics import LossScenario, latency_summary, payment_metrics, score_metrics
from scripts.benchmark_ieee_cis_or_creditcard import FEATURES, benchmark, split_time


def test_probability_metrics_and_empty_denominators():
    metrics = score_metrics([0, 1], [.25, .75])
    assert metrics["brier"] == .0625
    assert metrics["pr_auc_average_precision"] == metrics["pr_auc_trapezoidal"] == metrics["roc_auc"] == 1
    assert score_metrics([0], [0.1])["roc_auc"] is None
    assert score_metrics([1], [1])["pr_auc_average_precision"] is None
    with pytest.raises(ValueError):
        score_metrics([1], [np.nan])


def test_gmv_counterfactuals_and_cost():
    rows = [
        ("a", 0, 100., .55, "ALLOW", "R2_MEDIUM_ALLOW_CONFIRMED_LOW"),
        ("b", 0, 200., .8, "STEP_UP", "R4_HIGH_CRITIC_CHALLENGE_STRONG"),
        ("c", 0, 100., .9, "BLOCK", "R8_CRITICAL_DEFAULT"),
        ("d", 1, 400., .6, "REVIEW", "R5_HIGH_INSUFFICIENT_EVIDENCE"),
    ]
    frame = pd.DataFrame(rows, columns=["transaction_id","is_fraud","amount","risk_score","action","triggered_rule"])
    m = payment_metrics(frame, "INR")
    assert m["legitimate_blocked_gmv_rate"] == .25
    assert m["legitimate_intervention_gmv_rate"] == .75
    assert m["r2_legit_gmv_skipping_challenge"] == 100
    assert m["r4_legit_gmv_challenged_instead_of_blocked"] == 200
    assert m["released_from_baseline_block_legit_gmv"] == 300
    assert m["scenario"]["expected_loss_saved"] == -44
    assert payment_metrics(frame.iloc[3:], "INR")["legitimate_blocked_gmv_rate"] is None
    with pytest.raises(ValueError):
        LossScenario(contribution_margin=1.01)
    with pytest.raises(ValueError):
        payment_metrics(pd.concat([frame, frame]), "INR")


def test_latency_units_and_quantile_order():
    stats = latency_summary(pd.DataFrame({"latency_ms_detector": [1, 3, 5]}))["detector"]
    assert stats["n"] == 3 and stats["p50"] == 3 < stats["p95"] < stats["p99"] <= 5


def test_ulb_adapter_ties_and_post_decision_labels(tmp_path):
    rng = np.random.default_rng(4)
    data = pd.DataFrame(rng.normal(size=(100,len(FEATURES))),columns=FEATURES)
    data["Amount"] = np.arange(100)
    data["Time"] = np.arange(100) // 3
    data["Class"] = (np.arange(100) % 9 == 0).astype(int)
    train, val, test = split_time(data)
    assert train.Time.max() < val.Time.min() <= val.Time.max() < test.Time.min()
    path = tmp_path/"input.csv"
    data.to_csv(path, index=False)
    report, rows = benchmark(path)
    data.loc[test.index, "Class"] = 1 - data.loc[test.index, "Class"]
    data.to_csv(path,index=False)
    _, modified = benchmark(path)
    assert list(rows.action) == list(modified.action)
    np.testing.assert_array_equal(rows.risk_score, modified.risk_score)
    assert report["payments"]["currency"] == "source_units"
    assert rows.latency_ms_replay.ge(rows.latency_ms_policy).all()
    data.loc[0,"Amount"] = -2
    data.to_csv(path,index=False)
    with pytest.raises(ValueError):
        benchmark(path)
