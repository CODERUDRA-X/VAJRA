"""Full ULB creditcard.csv benchmark: strict chronological 60/20/20, no test-set tuning.

Protocol (what makes the number credible):
  * Rows sorted by Time; train = first 60%, validation = next 20%, test = last 20%.
  * Model choice + hyper-parameters: walk-forward (expanding-window) CV on TRAIN only.
  * Calibration (Platt vs isotonic): chosen on a chronological half-split of VALIDATION,
    then refit on all validation. Decision threshold also chosen on validation.
  * The TEST window is scored exactly once, after every choice is frozen.
  * ULB has only PCA features (no customer/device/history), so the MCP evidence tools are
    unavailable here: the critic is INSUFFICIENT_EVIDENCE. This measures ranking, calibration
    and gate friction -- NOT the full 5-tool VAJRA evidence path.

Usage:
  python scripts/benchmark_ulb_full.py --csv data/public/creditcard.csv --out evaluation_results/ulb_full
"""
import argparse
import json
import sys
import warnings
from pathlib import Path
from time import perf_counter_ns

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, precision_recall_curve, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchmark_ieee_cis_or_creditcard as base  # reuse the validated reader + checksum
from app.agents.detector import score_to_level
from app.policy.gate import decide
from app.schemas.evidence import CriticReview
from app.schemas.risk import DetectorOutput
from app.services.payment_metrics import brier_reference, payment_metrics, score_metrics

try:
    from xgboost import XGBClassifier
except Exception:  # xgboost is optional
    XGBClassifier = None

SEED = 42
warnings.filterwarnings("ignore")


def features(df, with_hour):
    x = df[base.FEATURES].copy()
    x["log_amount"] = np.log1p(df["Amount"])
    if with_hour:  # Time is seconds since first txn, so this is only an approximate day-cycle
        ang = 2 * np.pi * (df["Time"] % 86400) / 86400
        x["t_sin"], x["t_cos"] = np.sin(ang), np.cos(ang)
    return x.to_numpy(dtype=float)


def chrono_split(data):
    n = len(data)
    t1, t2 = data.Time.iloc[[int(.60 * n), int(.80 * n)]]
    return data[data.Time < t1], data[(data.Time >= t1) & (data.Time < t2)], data[data.Time >= t2]


def candidates():
    out = []
    for c in (0.01, 0.1, 1.0, 10.0):
        out.append((f"logreg_C{c}", "logreg", lambda c=c: make_pipeline(
            StandardScaler(), LogisticRegression(C=c, max_iter=3000, class_weight="balanced", random_state=SEED))))
    for lr in (0.05, 0.1):
        for leaf in (15, 31):
            out.append((f"hgb_lr{lr}_leaf{leaf}", "hist_gradient_boosting", lambda lr=lr, leaf=leaf:
                        HistGradientBoostingClassifier(learning_rate=lr, max_leaf_nodes=leaf, max_iter=300,
                                                       l2_regularization=1.0, random_state=SEED)))
    if XGBClassifier is not None:
        for depth in (4, 6):
            for spw in (1, 10):
                out.append((f"xgb_d{depth}_spw{spw}", "xgboost", lambda depth=depth, spw=spw: XGBClassifier(
                    n_estimators=400, learning_rate=0.05, max_depth=depth, subsample=0.8, colsample_bytree=0.8,
                    scale_pos_weight=spw, eval_metric="aucpr", tree_method="hist", n_jobs=-1, random_state=SEED)))
    return out


def walk_forward_ap(make, X, y, folds=4):
    """Expanding-window CV inside TRAIN only. Returns mean AP over folds with >=3 frauds."""
    edges = np.linspace(0, len(y), folds + 2).astype(int)
    scores = []
    for k in range(1, folds + 1):
        tr, va = slice(0, edges[k]), slice(edges[k], edges[k + 1])
        if y[tr].sum() < 5 or y[va].sum() < 3:
            continue
        m = make().fit(X[tr], y[tr])
        scores.append(average_precision_score(y[va], m.predict_proba(X[va])[:, 1]))
    return float(np.mean(scores)) if scores else -1.0, len(scores)


def logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


class Calibrator:
    def __init__(self, kind):
        self.kind = kind

    def fit(self, raw, y):
        if self.kind == "platt":
            self.m = LogisticRegression(C=1.0, max_iter=1000).fit(logit(raw).reshape(-1, 1), y)
        elif self.kind == "isotonic":
            self.m = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(raw, y)
        return self

    def __call__(self, raw):
        if self.kind == "none":
            return np.asarray(raw, dtype=float)
        if self.kind == "platt":
            return self.m.predict_proba(logit(raw).reshape(-1, 1))[:, 1]
        return np.clip(self.m.predict(raw), 1e-6, 1 - 1e-6)


def pick_calibrator(raw_val, y_val):
    half = len(y_val) // 2
    results = {}
    for kind in ("platt", "isotonic"):
        cal = Calibrator(kind).fit(raw_val[:half], y_val[:half])
        results[kind] = brier_score_loss(y_val[half:], cal(raw_val[half:]))
    best = min(results, key=results.get)
    return Calibrator(best).fit(raw_val, y_val), best, results


def best_f1_threshold(y, p):
    prec, rec, thr = precision_recall_curve(y, p)
    f1 = 2 * prec[:-1] * rec[:-1] / np.maximum(prec[:-1] + rec[:-1], 1e-12)
    return float(thr[int(np.argmax(f1))])


def bootstrap_ci(y, p, fn, n_boot=1000, seed=SEED):
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n_boot):
        idx = rng.integers(0, len(y), len(y))
        if y[idx].sum() == 0:
            continue
        vals.append(fn(y[idx], p[idx]))
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]


def point_metrics(y, p, thr):
    pred = p >= thr
    tp, fp = int((pred & (y == 1)).sum()), int((pred & (y == 0)).sum())
    fn = int((~pred & (y == 1)).sum())
    return dict(threshold=thr, tp=tp, fp=fp, fn=fn,
                precision=tp / (tp + fp) if tp + fp else None, recall=tp / (tp + fn) if tp + fn else None)


def run(path, with_hour, currency, n_latency, no_xgb=False):
    global XGBClassifier
    if no_xgb:
        XGBClassifier = None
    data = base.read_input(path)
    train, val, test = chrono_split(data)
    Xtr, ytr = features(train, with_hour), train.Class.to_numpy()
    Xva, yva = features(val, with_hour), val.Class.to_numpy()
    Xte, yte = features(test, with_hour), test.Class.to_numpy()
    print(f"rows={len(data)} train={len(train)}({ytr.sum()} fraud) val={len(val)}({yva.sum()}) test={len(test)}({yte.sum()})")
    if min(ytr.sum(), yva.sum(), yte.sum()) < 10:
        print("WARNING: very few frauds in a window; metrics will be noisy.")

    # 1. model selection on TRAIN walk-forward CV only
    table = []
    for name, family, make in candidates():
        ap, nf = walk_forward_ap(make, Xtr, ytr)
        table.append(dict(name=name, family=family, cv_ap=ap, folds_used=nf, make=make))
        print(f"  cv {name:28s} AP={ap:.4f} (folds={nf})")
    best = max(table, key=lambda r: r["cv_ap"])
    default_logreg = next(r for r in table if r["name"] == "logreg_C1.0")
    print("selected:", best["name"])

    def fit_and_score(entry):
        model = entry["make"]().fit(Xtr, ytr)
        raw_val, raw_test = model.predict_proba(Xva)[:, 1], model.predict_proba(Xte)[:, 1]
        cal, kind, cal_val = pick_calibrator(raw_val, yva)
        cal_val_scores = cal(raw_val)
        thr = best_f1_threshold(yva, cal_val_scores)
        cal_test = cal(raw_test)
        res = dict(model=entry["name"], family=entry["family"], cv_ap=entry["cv_ap"], calibrator=kind,
                   calibrator_halfsplit_val_brier=cal_val, test={})
        res["test"]["raw"] = score_metrics(yte, np.clip(raw_test, 0, 1))
        res["test"]["calibrated"] = score_metrics(yte, cal_test)
        res["test"]["pr_auc_ci95"] = bootstrap_ci(yte, cal_test, average_precision_score)
        res["test"]["roc_auc_ci95"] = bootstrap_ci(yte, cal_test, roc_auc_score)
        res["test"]["at_val_f1_threshold"] = point_metrics(yte, cal_test, thr)
        res["test"]["brier_reference"] = brier_reference(yte, res["test"]["calibrated"]["brier"], ytr.mean())
        for k in ("raw", "calibrated"):  # keep report readable
            res["test"][k].pop("reliability_bins", None) if k == "raw" else None
        return res, model, cal, cal_test

    result_best, model, cal, cal_test = fit_and_score(best)
    result_base, *_ = fit_and_score(default_logreg)  # the repo's original baseline family, same protocol

    # 2. VAJRA deterministic gate on the frozen calibrated scores (critic = INSUFFICIENT_EVIDENCE on ULB)
    records = []
    for i, (row, score) in enumerate(zip(test.itertuples(index=False), cal_test)):
        tid = f"ulb-row-{row.source_row}"
        score = float(score)
        tier = score_to_level(score)
        det = DetectorOutput(transaction_id=tid, risk_score=score, risk_level=tier, signals=[],
                             fraud_hypothesis="ULB PCA model score", model_source=best["family"])
        critic = CriticReview(transaction_id=tid, verdict="INSUFFICIENT_EVIDENCE", recommended_adjustment=tier,
                              counter_evidence=[], supporting_evidence_acknowledged=[],
                              critic_reasoning="No customer, device, or dispute history in this source.")
        d = decide(base.Authorization(tid), det, critic)
        records.append(dict(transaction_id=tid, elapsed_seconds=row.Time, amount=row.Amount, is_fraud=int(row.Class),
                            risk_score=score, action=d.action, triggered_rule=d.triggered_rule))
    frame = pd.DataFrame(records)
    payments = payment_metrics(frame, currency)

    # 3. real single-transaction latency on a sample of the test window (model + calibration + gate)
    sample_idx = np.linspace(0, len(test) - 1, min(n_latency, len(test))).astype(int)
    lat = []
    for i in sample_idx:
        x = Xte[i:i + 1]
        t0 = perf_counter_ns()
        s = float(cal(model.predict_proba(x)[:, 1])[0])
        tier = score_to_level(s)
        det = DetectorOutput(transaction_id="lat", risk_score=s, risk_level=tier, signals=[],
                             fraud_hypothesis="latency probe", model_source=best["family"])
        critic = CriticReview(transaction_id="lat", verdict="INSUFFICIENT_EVIDENCE", recommended_adjustment=tier,
                              counter_evidence=[], supporting_evidence_acknowledged=[], critic_reasoning="probe")
        decide(base.Authorization("lat"), det, critic)
        lat.append((perf_counter_ns() - t0) / 1e6)
    p50, p95, p99 = np.percentile(lat, [50, 95, 99])

    report = dict(
        input_sha256=base.checksum(path), input_rows=len(data), protocol="chronological 60/20/20; test scored once",
        xgboost_available=XGBClassifier is not None, with_hour_features=with_hour,
        splits={k: dict(n=len(p), fraud=int(p.Class.sum()), min_time=float(p.Time.min()), max_time=float(p.Time.max()))
                for k, p in (("train", train), ("validation", val), ("test", test))},
        cv_leaderboard=sorted([{k: v for k, v in r.items() if k != "make"} for r in table], key=lambda r: -r["cv_ap"]),
        selected=result_best, repo_baseline_default_logreg=result_base,
        vajra_gate=payments, latency_ms_single_txn=dict(n=len(lat), p50=float(p50), p95=float(p95), p99=float(p99)),
        caveat="ULB has no customer/device/history; MCP evidence unavailable, so this does not test the evidence path.")
    return report, frame


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--with-hour", action="store_true", help="add approximate day-cycle features from Time")
    ap.add_argument("--no-xgboost", action="store_true")
    ap.add_argument("--currency", default="EUR")
    ap.add_argument("--latency-samples", type=int, default=3000)
    a = ap.parse_args()
    report, frame = run(a.csv, a.with_hour, a.currency, a.latency_samples, a.no_xgboost)
    a.out.mkdir(parents=True, exist_ok=True)
    frame.to_csv(a.out / "transactions.csv", index=False)
    (a.out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False, default=float) + "\n")
    s, b = report["selected"], report["repo_baseline_default_logreg"]
    t, tb = s["test"], b["test"]
    print("\n===== TEST WINDOW (scored once) =====")
    print(f"model {s['model']} | calibrator {s['calibrator']} | test n={report['splits']['test']['n']} "
          f"fraud={report['splits']['test']['fraud']}")
    print(f"PR-AUC  selected {t['calibrated']['pr_auc_average_precision']:.4f}  95% CI {t['pr_auc_ci95'][0]:.3f}-{t['pr_auc_ci95'][1]:.3f}"
          f" | default logreg {tb['calibrated']['pr_auc_average_precision']:.4f}")
    print(f"ROC-AUC selected {t['calibrated']['roc_auc']:.4f} | Brier raw {t['raw']['brier']:.6f} -> calibrated {t['calibrated']['brier']:.6f}")
    pm = t["at_val_f1_threshold"]
    print(f"at val-F1 threshold {pm['threshold']:.3f}: TP={pm['tp']} FP={pm['fp']} FN={pm['fn']}")
    g = report["vajra_gate"]
    print("gate actions:", {k: v["count"] for k, v in g["by_action"].items()}, "| legit blocked GMV", g["legitimate_blocked_gmv"])
    L = report["latency_ms_single_txn"]
    print(f"latency single txn (n={L['n']}): p50 {L['p50']:.2f} p95 {L['p95']:.2f} p99 {L['p99']:.2f} ms")
    print("report:", a.out / "report.json")


if __name__ == "__main__":
    main()
