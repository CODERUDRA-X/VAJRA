"""Shared metrics for labeled authorization replays in one source currency."""
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
from sklearn.metrics import auc, average_precision_score, brier_score_loss, precision_recall_curve, roc_auc_score

ACTIONS = ("ALLOW", "STEP_UP", "REVIEW", "BLOCK")


@dataclass(frozen=True)
class LossScenario:
    """Illustrative assumptions, expressed in fractions of transaction amount."""
    step_up_prevents_fraud: float = 0.50
    review_prevents_fraud: float = 0.75
    step_up_loses_legitimate_sale: float = 0.10
    review_loses_legitimate_sale: float = 0.15
    contribution_margin: float = 0.20

    def __post_init__(self):
        if any(not 0 <= v <= 1 for v in asdict(self).values()):
            raise ValueError("Scenario assumptions must be finite probabilities")


def score_metrics(labels, scores):
    y = np.asarray(labels)
    p = np.asarray(scores, dtype=float)
    if (y.ndim != 1 or p.shape != y.shape or not len(y) or not np.isin(y, [0, 1]).all()
            or not np.isfinite(p).all() or ((p < 0) | (p > 1)).any()):
        raise ValueError("Invalid probability or binary outcome series")
    both = len(np.unique(y)) == 2
    pr_area = None
    if both:
        precision, recall, _ = precision_recall_curve(y, p)
        pr_area = float(auc(recall, precision))
    bins = np.minimum((p * 10).astype(int), 9)
    reliability = []
    for i in np.unique(bins):
        mask = bins == i
        reliability.append(dict(lower=float(i / 10), upper=float((i + 1) / 10),
                                count=int(mask.sum()), mean_score=float(p[mask].mean()),
                                fraud_rate=float(y[mask].mean())))
    return dict(n=len(y), fraud_count=int(y.sum()), prevalence=float(y.mean()),
                pr_auc_average_precision=float(average_precision_score(y, p)) if both else None,
                pr_auc_trapezoidal=pr_area,
                roc_auc=float(roc_auc_score(y, p)) if both else None,
                brier=float(brier_score_loss(y, p)), reliability_bins=reliability)


def brier_reference(labels, model_brier, training_prevalence):
    """Compare against a constant forecast learned entirely before the test window."""
    if not 0 <= training_prevalence <= 1:
        raise ValueError("Invalid training prevalence")
    labels = np.asarray(labels)
    reference = float(np.mean((labels - training_prevalence) ** 2))
    return {"training_prevalence": float(training_prevalence), "constant_brier": reference,
            "skill_vs_constant": float(1 - model_brier / reference) if reference else None}


def payment_metrics(records, currency, scenario=None):
    scenario = scenario or LossScenario()
    df = pd.DataFrame(records)
    scores = score_metrics(df["is_fraud"], df["risk_score"])
    fraud = df["is_fraud"].eq(1)
    amount = df["amount"].astype(float)
    action = df["action"]
    if (not np.isfinite(amount).all() or (amount < 0).any() or not action.isin(ACTIONS).all()
            or df["transaction_id"].duplicated().any()):
        raise ValueError("Invalid amount, action or duplicate transaction")
    legitimate = ~fraud
    def gmv(mask):
        return round(float(amount[mask].sum()), 2)

    base_block = df["risk_score"].ge(0.5)
    block = action.eq("BLOCK")
    friction = action.ne("ALLOW")
    def rate(numerator, denominator):
        return float(numerator / denominator) if denominator else None

    breakdown = {
        name: dict(count=int(action.eq(name).sum()),
                   fraud_gmv=gmv(fraud & action.eq(name)), legit_gmv=gmv(legitimate & action.eq(name)))
        for name in ACTIONS
    }
    prevention = {"ALLOW": 0., "STEP_UP": scenario.step_up_prevents_fraud,
                  "REVIEW": scenario.review_prevents_fraud, "BLOCK": 1.}
    lost_sale = {"ALLOW": 0., "STEP_UP": scenario.step_up_loses_legitimate_sale,
                 "REVIEW": scenario.review_loses_legitimate_sale, "BLOCK": 1.}
    def expected(actions):
        fraud_loss = (amount[fraud] * (1 - actions[fraud].map(prevention))).sum()
        lost_margin = (amount[legitimate] * actions[legitimate].map(lost_sale)).sum() * scenario.contribution_margin
        return float(fraud_loss + lost_margin)

    base_loss = expected(pd.Series(np.where(base_block, "BLOCK", "ALLOW"), index=df.index))
    policy_loss = expected(action)
    rule = df["triggered_rule"]
    return dict(currency=currency, scores=scores, by_action=breakdown,
                legitimate_gmv=gmv(legitimate), fraud_gmv=gmv(fraud),
                legitimate_blocked_gmv=gmv(legitimate & block),
                legitimate_intervened_gmv=gmv(legitimate & friction),
                legitimate_blocked_gmv_rate=rate(amount[legitimate & block].sum(), amount[legitimate].sum()),
                legitimate_intervention_gmv_rate=rate(amount[legitimate & friction].sum(), amount[legitimate].sum()),
                legitimate_intervention_count_rate=rate((legitimate & friction).sum(), legitimate.sum()),
                released_from_baseline_block_legit_gmv=gmv(legitimate & base_block & ~block),
                newly_blocked_legit_gmv=gmv(legitimate & ~base_block & block),
                r2_legit_gmv_skipping_challenge=gmv(legitimate & rule.eq("R2_MEDIUM_ALLOW_CONFIRMED_LOW")),
                r4_legit_gmv_challenged_instead_of_blocked=gmv(legitimate & rule.eq("R4_HIGH_CRITIC_CHALLENGE_STRONG")),
                scenario=dict(assumptions=asdict(scenario), baseline_expected_loss=round(base_loss, 2),
                              policy_expected_loss=round(policy_loss, 2),
                              expected_loss_saved=round(base_loss - policy_loss, 2)))


def latency_summary(frame):
    columns = [c for c in frame if c.startswith("latency_ms_")]
    summary = {}
    for col in columns:
        values = frame[col].to_numpy(dtype=float)
        if not len(values) or not np.isfinite(values).all() or (values < 0).any():
            raise ValueError("Invalid latency series")
        p50, p95, p99 = np.percentile(values, [50, 95, 99])
        summary[col.removeprefix("latency_ms_")] = dict(n=len(values), p50=float(p50),
                                                        p95=float(p95), p99=float(p99))
    return summary
