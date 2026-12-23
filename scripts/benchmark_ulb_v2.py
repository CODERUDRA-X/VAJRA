"""ULB v2: rolling-origin out-of-time backtest (every prediction is made on data AFTER its training data).

Why v2: the single 60/20/20 test window held only 75 frauds (CI too wide to rank models).
Here the time-sorted data is cut into K equal chunks. For test chunk f (f >= first_test_chunk) the
models train only on chunks < f (first 75% of that history = fit, last 25% = calibration/threshold window).
Out-of-time predictions from all folds are pooled, giving many more frauds for the same honest protocol.

Pre-declared (no per-fold model picking): every candidate is reported. Primary = xgb_d6_spw10_x3.
Calibrator (platt vs isotonic) is chosen INSIDE each fold on its own calibration window only.
Isotonic creates tied scores that hurt ranking, so raw-score ranking AND calibrated probabilities are both reported.

DISCLOSURE: v1 (60/20/20) was inspected before v2 was designed, so v2 is not a fully blind confirmation.
The clean confirmation is running this frozen script on a different dataset (IEEE-CIS / BAF).

Usage:
  python scripts/benchmark_ulb_v2.py --csv data/public/creditcard.csv --out evaluation_results/ulb_v2
"""
import argparse
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchmark_ulb_full as v1  # reuse features, calibrators, thresholds
from benchmark_ulb_full import base

warnings.filterwarnings("ignore")
SEED = 42
REFERENCE = "logreg_default"


class SeedAvg:
    def __init__(self, makers):
        self.makers = makers

    def fit(self, X, y):
        self.ms = [m().fit(X, y) for m in self.makers]
        return self

    def predict_proba(self, X):
        return np.mean([m.predict_proba(X) for m in self.ms], axis=0)


def model_zoo(no_xgb):
    zoo = {
        REFERENCE: lambda: make_pipeline(StandardScaler(), LogisticRegression(
            C=1.0, max_iter=3000, class_weight="balanced", random_state=SEED)),
        "logreg_C0.01": lambda: make_pipeline(StandardScaler(), LogisticRegression(
            C=0.01, max_iter=3000, class_weight="balanced", random_state=SEED)),
        "hgb_lr0.05_leaf15": lambda: HistGradientBoostingClassifier(
            learning_rate=0.05, max_leaf_nodes=15, max_iter=300, l2_regularization=1.0, random_state=SEED),
    }
    if not no_xgb and v1.XGBClassifier is not None:
        def xgb(depth, seed):
            return lambda: v1.XGBClassifier(
                n_estimators=400, learning_rate=0.05, max_depth=depth, subsample=0.8, colsample_bytree=0.8,
                scale_pos_weight=10, eval_metric="aucpr", tree_method="hist", n_jobs=-1, random_state=seed)
        zoo["xgb_d4_spw10"] = xgb(4, SEED)
        zoo["xgb_d6_spw10_x3"] = lambda: SeedAvg([xgb(6, s) for s in (SEED, SEED + 1, SEED + 2)])
    return zoo


def stratified_bootstrap(y, scores, n_boot, seed=SEED):
    """CI for AP per model and paired AP difference vs REFERENCE (same resampled rows)."""
    rng = np.random.default_rng(seed)
    pos, neg = np.flatnonzero(y == 1), np.flatnonzero(y == 0)
    ap = {k: [] for k in scores}
    for _ in range(n_boot):
        idx = np.concatenate([rng.choice(pos, len(pos)), rng.choice(neg, len(neg))])
        for k, s in scores.items():
            ap[k].append(average_precision_score(y[idx], s[idx]))
    out = {}
    for k, v in ap.items():
        v = np.array(v)
        entry = dict(ap_ci95=[float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))])
        if k != REFERENCE and REFERENCE in ap:
            d = v - np.array(ap[REFERENCE])
            entry["ap_diff_vs_reference_mean"] = float(d.mean())
            entry["ap_diff_vs_reference_ci95"] = [float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))]
            entry["prob_better_than_reference"] = float((d > 0).mean())
        out[k] = entry
    return out


def run(path, chunks, first_test, with_hour, n_boot, no_xgb, skip_gate, currency):
    data = base.read_input(path)
    X_all, y_all = v1.features(data, with_hour), data.Class.to_numpy()
    n = len(data)
    edges = [int(i * n / chunks) for i in range(chunks + 1)]
    zoo = model_zoo(no_xgb)
    names = list(zoo) + ["ensemble_xgb_logreg" if "xgb_d6_spw10_x3" in zoo else "ensemble_hgb_logreg"]
    ens_src = "xgb_d6_spw10_x3" if "xgb_d6_spw10_x3" in zoo else "hgb_lr0.05_leaf15"
    primary = ens_src
    store = {k: dict(raw=[], cal=[]) for k in names}
    meta, folds = [], []
    for f in range(first_test, chunks):
        hist_end, te_lo, te_hi = edges[f], edges[f], edges[f + 1]
        cut = int(.75 * hist_end)
        fit, cal_w, te = slice(0, cut), slice(cut, hist_end), slice(te_lo, te_hi)
        yfit, ycal, yte = y_all[fit], y_all[cal_w], y_all[te]
        if min(yfit.sum(), ycal.sum()) < 5 or yte.sum() < 1:
            print(f"fold {f}: skipped (too few frauds: fit={yfit.sum()} cal={ycal.sum()} test={yte.sum()})")
            continue
        info = dict(fold=f, fit_rows=cut, cal_rows=hist_end - cut, test_rows=te_hi - te_lo,
                    fit_fraud=int(yfit.sum()), cal_fraud=int(ycal.sum()), test_fraud=int(yte.sum()),
                    test_time=[float(data.Time.iloc[te_lo]), float(data.Time.iloc[te_hi - 1])])
        cal_scores_cal_win, test_cal = {}, {}
        for name, make in zoo.items():
            m = make().fit(X_all[fit], yfit)
            raw_cal, raw_te = m.predict_proba(X_all[cal_w])[:, 1], m.predict_proba(X_all[te])[:, 1]
            cal, kind, _ = v1.pick_calibrator(raw_cal, ycal)
            cal_scores_cal_win[name], test_cal[name] = cal(raw_cal), cal(raw_te)
            store[name]["raw"].append(raw_te)
            store[name]["cal"].append(test_cal[name])
            info.setdefault("calibrator", {})[name] = kind
            info.setdefault("fold_ap_cal", {})[name] = (float(average_precision_score(yte, test_cal[name]))
                                                         if yte.sum() else None)
            info.setdefault("thr", {})[name] = v1.best_f1_threshold(ycal, cal_scores_cal_win[name])
        ens = names[-1]
        e_cal_win = .5 * (cal_scores_cal_win[ens_src] + cal_scores_cal_win[REFERENCE])
        e_te = .5 * (test_cal[ens_src] + test_cal[REFERENCE])
        store[ens]["raw"].append(e_te)
        store[ens]["cal"].append(e_te)
        info["thr"][ens] = v1.best_f1_threshold(ycal, e_cal_win)
        info["fold_ap_cal"][ens] = float(average_precision_score(yte, e_te))
        meta.append(info)
        folds.append((te_lo, te_hi, info))
        print(f"fold {f}: test frauds={info['test_fraud']} rows={info['test_rows']} | AP(cal) "
              + " ".join(f"{k[:14]}={v:.3f}" for k, v in info["fold_ap_cal"].items() if v is not None))
    if not folds:
        raise SystemExit("No usable folds: lower --first-test-chunk or --chunks")

    idx = np.concatenate([np.arange(a, b) for a, b, _ in folds])
    y = y_all[idx]
    cal_scores = {k: np.concatenate(store[k]["cal"]) for k in names}
    raw_scores = {k: np.concatenate(store[k]["raw"]) for k in names}
    ci = stratified_bootstrap(y, cal_scores, n_boot)
    models = {}
    for k in names:
        c, r = cal_scores[k], raw_scores[k]
        pt = dict(tp=0, fp=0, fn=0)
        for (a, b, info), part in zip(folds, np.cumsum([0] + [b - a for a, b, _ in folds])[:-1]):
            sl = slice(part, part + (b - a))
            m = v1.point_metrics(y[sl], c[sl], info["thr"][k])
            for key in pt:
                pt[key] += m[key]
        pt["precision"] = pt["tp"] / (pt["tp"] + pt["fp"]) if pt["tp"] + pt["fp"] else None
        pt["recall"] = pt["tp"] / (pt["tp"] + pt["fn"]) if pt["tp"] + pt["fn"] else None
        models[k] = dict(
            pr_auc_calibrated=float(average_precision_score(y, c)), roc_auc_calibrated=float(roc_auc_score(y, c)),
            brier_calibrated=float(brier_score_loss(y, c)),
            pr_auc_raw_ranking=float(average_precision_score(y, r)) if k not in names[-1:] else None,
            brier_raw=float(brier_score_loss(y, np.clip(r, 0, 1))) if k not in names[-1:] else None,
            unique_calibrated_scores=int(len(np.unique(c))), at_fold_f1_thresholds=pt, **ci[k])

    gate = None
    if not skip_gate:
        from app.agents.detector import score_to_level
        from app.policy.gate import decide
        from app.schemas.evidence import CriticReview
        from app.schemas.risk import DetectorOutput
        from app.services.payment_metrics import payment_metrics
        sub = data.iloc[idx]
        recs = []
        for row, score in zip(sub.itertuples(index=False), cal_scores[primary]):
            tid, score = f"ulb-row-{row.source_row}", float(score)
            tier = score_to_level(score)
            det = DetectorOutput(transaction_id=tid, risk_score=score, risk_level=tier, signals=[],
                                 fraud_hypothesis="ULB PCA model score", model_source="ulb_v2")
            critic = CriticReview(transaction_id=tid, verdict="INSUFFICIENT_EVIDENCE", recommended_adjustment=tier,
                                  counter_evidence=[], supporting_evidence_acknowledged=[],
                                  critic_reasoning="No customer, device, or dispute history in this source.")
            d = decide(base.Authorization(tid), det, critic)
            recs.append(dict(transaction_id=tid, amount=row.Amount, is_fraud=int(row.Class), risk_score=score,
                             action=d.action, triggered_rule=d.triggered_rule))
        gate = payment_metrics(pd.DataFrame(recs), currency)

    report = dict(
        input_sha256=base.checksum(path), input_rows=n, protocol="rolling-origin out-of-time backtest",
        chunks=chunks, first_test_chunk=first_test, with_hour_features=with_hour, primary_model=primary,
        pooled=dict(n=int(len(y)), frauds=int(y.sum()), prevalence=float(y.mean())), folds=meta, models=models,
        vajra_gate_primary=gate, bootstrap=dict(n=n_boot, kind="stratified row bootstrap (ignores time dependence)"),
        disclosure="v1 test window was inspected before v2 design; confirm on a different dataset.",
        caveat="ULB has no customer/device/history; MCP evidence tools not exercised.")
    out = pd.DataFrame({"source_row": data.source_row.to_numpy()[idx], "time": data.Time.to_numpy()[idx], "is_fraud": y})
    for k in names:
        out[f"cal_{k}"], out[f"raw_{k}"] = cal_scores[k], raw_scores[k]
    return report, out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--chunks", type=int, default=6)
    ap.add_argument("--first-test-chunk", type=int, default=2)
    ap.add_argument("--with-hour", action="store_true")
    ap.add_argument("--n-boot", type=int, default=500)
    ap.add_argument("--no-xgboost", action="store_true")
    ap.add_argument("--skip-gate", action="store_true")
    ap.add_argument("--currency", default="EUR")
    a = ap.parse_args()
    report, out = run(a.csv, a.chunks, a.first_test_chunk, a.with_hour, a.n_boot, a.no_xgboost, a.skip_gate, a.currency)
    a.out.mkdir(parents=True, exist_ok=True)
    out.to_csv(a.out / "oot_predictions.csv", index=False)
    (a.out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False, default=float) + "\n")
    p = report["pooled"]
    print(f"\n===== POOLED OUT-OF-TIME ({p['n']} rows, {p['frauds']} frauds) =====")
    print(f"{'model':24s} {'PR-AUC cal':>10s} {'95% CI':>15s} {'PR-AUC raw':>10s} {'ROC':>6s} {'Brier cal':>10s} {'P(>ref)':>8s}")
    for k, m in report["models"].items():
        raw = f"{m['pr_auc_raw_ranking']:.4f}" if m["pr_auc_raw_ranking"] is not None else "   -"
        pb = f"{m['prob_better_than_reference']:.2f}" if "prob_better_than_reference" in m else "  ref"
        print(f"{k:24s} {m['pr_auc_calibrated']:10.4f} {m['ap_ci95'][0]:7.3f}-{m['ap_ci95'][1]:.3f} {raw:>10s} "
              f"{m['roc_auc_calibrated']:6.3f} {m['brier_calibrated']:10.6f} {pb:>8s}")
    pm = report["models"][report["primary_model"]]["at_fold_f1_thresholds"]
    print(f"primary {report['primary_model']} @ per-fold F1 thr: TP={pm['tp']} FP={pm['fp']} FN={pm['fn']} "
          f"precision={pm['precision']} recall={pm['recall']}")
    if report["vajra_gate_primary"]:
        g = report["vajra_gate_primary"]
        print("gate actions:", {k: v["count"] for k, v in g["by_action"].items()}, "| expected_loss_saved",
              g["scenario"]["expected_loss_saved"])
    print("report:", a.out / "report.json")


if __name__ == "__main__":
    main()
