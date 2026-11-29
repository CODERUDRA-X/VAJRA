"""Evaluate shared baseline scores, policy actions, GMV and monotonic stage durations."""

import os
import argparse
import hashlib
from tempfile import NamedTemporaryFile
import sys
import json
import time
import asyncio
from pathlib import Path
from dataclasses import asdict

import pandas as pd

from app.services.payment_metrics import LossScenario, brier_reference, latency_summary, payment_metrics
from app.services.data_split import load_splits
from app.models.baseline import probability_pair, train_baseline, predict_risk, evaluate_model, TrainedModel
from app.services.risk_engine import run_pipeline, run_pipeline_async
from app.schemas.transaction import Transaction
from app.mcp.client import mcp_session, USE_REAL_MCP

from app.policy.gate import FRAUD_MISS_COST_INR, FALSE_POSITIVE_COST_INR, \
    STEP_UP_FRICTION_COST_INR, REVIEW_OPERATIONAL_COST_INR

RESULTS_DIR = Path(__file__).parent.parent.parent / "evaluation_results"

# Bounded retries for a single transaction's pipeline run before giving
# up and failing the whole evaluation loudly. Added after a real hang
# was diagnosed (see app/mcp/client.py's module docstring): with no
# timeout and no retry bound, a single stuck call could stall the
# entire 135-row run indefinitely with zero visibility. This does NOT
# silently drop a transaction from the evaluated set on failure --
# dropping a held-out row would change the effective sample size /
# metrics denominator, which is a methodology change this fix
# deliberately avoids. On exhausted retries, the run stops and reports
# the exact transaction and stage that failed.
MAX_TRANSACTION_RETRIES = int(os.environ.get("AEGIS_EVAL_MAX_RETRIES", "2"))


def evaluate_baseline_only(model: TrainedModel, test_df: pd.DataFrame, threshold: float = 0.5) -> dict:
    """Baseline ML model alone, no agent layer. Wraps app.models.baseline.evaluate_model."""
    return evaluate_model(model, test_df, threshold=threshold)


def evaluate_full_pipeline(
    model: TrainedModel,
    test_df: pd.DataFrame,
    use_llm_detector: bool = False,
    use_llm_critic: bool = False,
    critic_label: str | None = None,
    loss_scenario: LossScenario | None = None,
) -> tuple[dict, list[dict]]:
    """
    Runs the full Detector->Investigator->Critic->Policy Gate pipeline
    over every row in test_df and computes both binary classification
    metrics (BLOCK vs. everything-else, see module docstring) and the
    full 4-action breakdown + cost simulation.

    SYNCHRONOUS SIGNATURE, RETURN VALUE, AND SEMANTICS ARE UNCHANGED --
    this is now a thin wrapper around _evaluate_full_pipeline_async()
    (asyncio.run(...)), which does the actual work. The rewrite exists
    solely to fix a real hang diagnosed on Windows (see
    app/mcp/client.py's module docstring): the per-transaction loop
    previously called the sync run_pipeline(), which independently
    spawned 5 new MCP subprocesses per transaction (675 total for a
    135-row run) with zero timeout and zero progress logging. Nothing
    about WHAT is computed, WHICH rows are evaluated, or HOW metrics are
    derived has changed -- only the transport/observability mechanics.
    """
    return asyncio.run(_evaluate_full_pipeline_async(
        model, test_df, use_llm_detector=use_llm_detector,
        use_llm_critic=use_llm_critic, critic_label=critic_label, loss_scenario=loss_scenario,
    ))


async def _evaluate_full_pipeline_async(
    model: TrainedModel,
    test_df: pd.DataFrame,
    use_llm_detector: bool = False,
    use_llm_critic: bool = False,
    critic_label: str | None = None,
    loss_scenario: LossScenario | None = None,
) -> tuple[dict, list[dict]]:
    """
    Async implementation backing evaluate_full_pipeline(). Three
    concrete changes versus the original synchronous loop, all purely
    mechanical (no change to evaluation methodology):

    1. PERSISTENT MCP SESSION: opens exactly ONE MCP subprocess/session
       (via app.mcp.client.mcp_session()) for the entire test_df loop,
       reused across all transactions' evidence retrieval, instead of
       each transaction independently spawning 5 new subprocesses. This
       was the primary confirmed cause of the multi-minute stall.

    2. PROGRESS LOGGING: prints "Evaluating i/N (txn_id) ..." before
       each transaction and how long it took after, flushed
       immediately -- so a slow run is now visibly progressing (or
       visibly stuck on a specific, named transaction) instead of
       producing zero output for its entire duration.

    3. BOUNDED RETRIES: each transaction gets up to
       MAX_TRANSACTION_RETRIES attempts (each individual Gemini call is
       itself timeout-bounded via app.agents._llm_timeout.generate,
       and each MCP call via app.mcp.client's MCP_CALL_TIMEOUT_SECONDS).
       If a transaction still fails after all retries, the run STOPS and
       raises a clear, specific error naming the transaction_id, its
       index, and the underlying exception -- it does NOT silently skip
       the row and continue, because dropping a held-out transaction
       from the evaluated set would change the metrics denominator,
       which is a methodology change this fix must not make on its own.
    """
    from sklearn.metrics import precision_score, recall_score, f1_score, confusion_matrix

    y_true = []
    y_pred_block = []
    action_counts = {"ALLOW": 0, "STEP_UP": 0, "REVIEW": 0, "BLOCK": 0}
    cost_by_action = {"ALLOW": 0.0, "STEP_UP": 0.0, "REVIEW": 0.0, "BLOCK": 0.0}
    total_cost = 0.0
    rule_trigger_counts: dict[str, int] = {}
    per_transaction_records = []

    n_total = len(test_df)
    if not n_total:
        raise ValueError("Evaluation requires at least one row")
    run_start = time.monotonic()

    # IMPORTANT: on an unrecoverable per-transaction failure, we do NOT
    # raise from inside the `async with mcp_session()` block below.
    # Raising there was confirmed (via a real Windows run) to make anyio's
    # stdio_client/ClientSession __aexit__ wrap our RuntimeError inside a
    # nested ExceptionGroup during its own subprocess cleanup -- technically
    # correct per Python's structured-concurrency semantics, but it buries
    # the actual error under several layers of "unhandled errors in a
    # TaskGroup" noise. Instead, we record the failure here and `break` out
    # of the loop, let the `async with` block exit normally (clean
    # subprocess teardown, no pending exception to interact with), and only
    # raise the clear, single-traceback RuntimeError AFTER that.
    failure_info = None

    async with mcp_session() as session:
        for i, (_, row) in enumerate(test_df.iterrows(), start=1):
            txn = Transaction(**row.to_dict())
            print(f"Evaluating {i}/{n_total} ({txn.transaction_id}) ...", flush=True)
            txn_start = time.monotonic()

            result = None
            last_error = None
            for attempt in range(1, MAX_TRANSACTION_RETRIES + 1):
                try:
                    result = await run_pipeline_async(
                        txn, model, mcp_session=session,
                        use_llm_detector=use_llm_detector,
                        use_llm_critic=use_llm_critic,
                    )
                    if use_llm_critic and result.critic.execution.mode != "gemini":
                        raise RuntimeError("Live critic unavailable for evaluation")
                    break
                except Exception as e:
                    result = None
                    last_error = e
                    print(
                        f"  [WARN] {txn.transaction_id} attempt {attempt}/{MAX_TRANSACTION_RETRIES} "
                        f"failed: {type(e).__name__}: {e}",
                        flush=True,
                    )

            if result is None:
                elapsed_total = time.monotonic() - run_start
                failure_info = (i, txn.transaction_id, last_error, elapsed_total)
                break

            txn_elapsed = time.monotonic() - txn_start
            print(f"  -> {result.decision.action} in {txn_elapsed:.2f}s", flush=True)

            is_fraud = int(txn.is_fraud)
            predicted_block = 1 if result.decision.action == "BLOCK" else 0

            y_true.append(is_fraud)
            y_pred_block.append(predicted_block)

            action_counts[result.decision.action] += 1
            cost_by_action[result.decision.action] += result.decision.estimated_cost_inr
            total_cost += result.decision.estimated_cost_inr
            rule_trigger_counts[result.decision.triggered_rule] = (
                rule_trigger_counts.get(result.decision.triggered_rule, 0) + 1
            )

            per_transaction_records.append({
                "transaction_id": txn.transaction_id,
                "is_fraud": is_fraud,
                "risk_score": result.detector.risk_score,
                "risk_level": result.detector.risk_level,
                "critic_verdict": result.critic.verdict,
                "critic_adjustment": result.critic.recommended_adjustment,
                "action": result.decision.action,
                "triggered_rule": result.decision.triggered_rule,
                "estimated_cost_inr": result.decision.estimated_cost_inr,
                "amount": txn.amount_inr,
                "attempts": attempt,
                "latency_ms_row_including_retries": txn_elapsed * 1000,
                **{"latency_ms_" + stage: ms for stage, ms in result.latency_ms.items()},
            })
    # `async with mcp_session()` has now exited cleanly (subprocess closed
    # normally) regardless of whether failure_info was set -- safe to raise
    # below with a single, uncluttered traceback.

    if failure_info is not None:
        i, txn_id, last_error, elapsed_total = failure_info
        raise RuntimeError(
            f"Evaluation FAILED at transaction {i}/{n_total} "
            f"(transaction_id={txn_id}) after {MAX_TRANSACTION_RETRIES} attempts. "
            f"Last error: {type(last_error).__name__}: {last_error}. "
            f"{i - 1} transactions were evaluated successfully before this failure "
            f"({elapsed_total:.1f}s elapsed). The evaluated set was NOT completed, so no "
            f"evaluation_report.json was written -- this is a hard stop, not a silent skip, "
            f"because dropping this row would change the held-out metrics denominator."
        ) from last_error

    total_elapsed = time.monotonic() - run_start
    print(f"Evaluation loop complete: {n_total}/{n_total} transactions in {total_elapsed:.1f}s "
          f"({total_elapsed / n_total:.2f}s/txn average).", flush=True)

    tn, fp, fn, tp = confusion_matrix(y_true, y_pred_block, labels=[0, 1]).ravel()

    label = critic_label or ("AEGIS-SWARM (LLM critic)" if use_llm_critic else "AEGIS-SWARM (dev critic, non-LLM)")

    metrics = {
        "system_label": label,
        "n_test": len(test_df),
        "binary_metrics_block_vs_rest": {
            "precision": round(float(precision_score(y_true, y_pred_block, zero_division=0)), 4),
            "recall": round(float(recall_score(y_true, y_pred_block, zero_division=0)), 4),
            "f1": round(float(f1_score(y_true, y_pred_block, zero_division=0)), 4),
            "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        },
        "action_distribution": action_counts,
        "cost_by_action_inr": {k: round(v, 2) for k, v in cost_by_action.items()},
        "total_estimated_cost_inr": round(total_cost, 2),
        "avg_cost_per_transaction_inr": round(total_cost / len(test_df), 2) if len(test_df) else 0,
        "rule_trigger_counts": rule_trigger_counts,
        "cost_model_assumptions": {
            "fraud_miss_cost_inr": FRAUD_MISS_COST_INR,
            "false_positive_cost_inr": FALSE_POSITIVE_COST_INR,
            "step_up_friction_cost_inr": STEP_UP_FRICTION_COST_INR,
            "review_operational_cost_inr": REVIEW_OPERATIONAL_COST_INR,
            "disclosure": "These are STATED ASSUMPTIONS for cost simulation, not measured real-world figures.",
        },
    }

    metrics["payments"] = payment_metrics(per_transaction_records, "INR", loss_scenario)
    metrics["latency_ms"] = latency_summary(pd.DataFrame(per_transaction_records))
    return metrics, per_transaction_records


def compute_baseline_only_cost(model: TrainedModel, test_df: pd.DataFrame, threshold: float = 0.5) -> dict:
    """
    Cost simulation for the baseline-alone system, using the SAME cost
    model as the full pipeline, for apples-to-apples comparison. The
    baseline only has a binary decision (flag >= threshold -> effectively
    BLOCK; below -> ALLOW) -- it has no STEP_UP/REVIEW option, which is
    itself part of the comparison story (see README "why AEGIS is
    different").
    """
    y_true = test_df["is_fraud"].astype(int).to_numpy()
    y_score = predict_risk(model, test_df)
    y_pred = (y_score >= threshold).astype(int)

    total_cost = 0.0
    for actual, predicted in zip(y_true, y_pred):
        if predicted == 1:  # baseline "blocks"
            total_cost += 0.0 if actual == 1 else FALSE_POSITIVE_COST_INR
        else:  # baseline "allows"
            total_cost += FRAUD_MISS_COST_INR if actual == 1 else 0.0

    return {
        "total_estimated_cost_inr": round(total_cost, 2),
        "avg_cost_per_transaction_inr": round(total_cost / len(test_df), 2) if len(test_df) else 0,
    }


def decompose_recall_gap(model: TrainedModel, test_df: pd.DataFrame, per_txn_df: pd.DataFrame) -> dict:
    """Attribute missed hard blocks by observed comparator score and gate rule."""
    missed = per_txn_df[(per_txn_df.is_fraud == 1) & (per_txn_df.action != "BLOCK")]
    below = missed[missed.risk_score < 0.5]
    above = missed[missed.risk_score >= 0.5]
    changed = above[above.triggered_rule.isin(("R2_MEDIUM_ALLOW_CONFIRMED_LOW",
                                               "R4_HIGH_CRITIC_CHALLENGE_STRONG",
                                               "R9_CRITICAL_STRONG_CHALLENGE"))]
    return {
        "total_missed_fraud_cases": len(missed),
        "baseline_would_also_miss": {"count": len(below), "transaction_ids": below.transaction_id.tolist(),
                                     "explanation": "Score below the binary comparator threshold of 0.5."},
        "critic_deescalated_a_baseline_catch": {
            "count": len(changed), "transaction_ids": changed.transaction_id.tolist(),
            "to_step_up_partial_mitigation": int((changed.action == "STEP_UP").sum()),
            "to_allow_full_miss": int((changed.action == "ALLOW").sum()),
            "to_review": int((changed.action == "REVIEW").sum()),
            "explanation": "Above the binary comparator threshold and routed by R2, R4 or R9."},
        "other_routing_above_threshold_count": len(above) - len(changed),
    }


def run_full_evaluation(
    model_backend: str = "logistic_regression",
    use_llm_critic: bool = False,
    test_subset_size: int | None = None,
    loss_scenario: LossScenario | None = None,
) -> dict:
    """
    Top-level entry point: trains the baseline, runs both evaluation
    modes on the SAME held-out test set, and writes a combined report.

    Args:
        test_subset_size: if given, evaluates only the FIRST N rows of
            the held-out test split instead of all of them. This exists
            so a small, fast smoke-test run (e.g. 5-10 transactions) can
            verify the pipeline is progressing and producing sane output
            BEFORE committing to a full 135-row run -- recommended after
            any change to the evaluation harness itself. A subset run is
            clearly labeled in the report ("is_subset_run": true,
            "requested_subset_size") specifically so it can never be
            mistaken for, or accidentally reported as, the real full
            held-out evaluation. The subset is always the first N rows
            of the SAME deterministic split from
            app.services.data_split.load_splits() -- no new sampling,
            no change to which rows exist in the held-out test set.
    """
    if test_subset_size is not None and test_subset_size < 1:
        raise ValueError("Subset size must be positive")
    splits = load_splits()
    model = train_baseline(splits["train"], backend=model_backend, validation=splits["val"])

    test_df = splits["test"]
    is_subset_run = test_subset_size is not None and test_subset_size < len(test_df)
    if is_subset_run:
        test_df = test_df.head(test_subset_size).reset_index(drop=True)
        print(f"[SUBSET RUN] Evaluating only the first {test_subset_size}/{len(splits['test'])} "
              f"held-out test rows. This is a smoke test, NOT the full evaluation -- "
              f"do not report these numbers as final metrics.", flush=True)

    baseline_metrics = evaluate_baseline_only(model, test_df)
    raw, calibrated = probability_pair(model, test_df)
    baseline_metrics["calibration"] = {"method": "platt", "validation_rows": model.calibration_rows,
        "raw_brier": float(((raw - test_df.is_fraud) ** 2).mean()),
        "calibrated_brier": float(((calibrated - test_df.is_fraud) ** 2).mean())}
    baseline_cost = compute_baseline_only_cost(model, test_df)
    baseline_metrics["cost_simulation"] = baseline_cost

    pipeline_metrics, per_txn = evaluate_full_pipeline(
        model, test_df, use_llm_detector=False, use_llm_critic=use_llm_critic, loss_scenario=loss_scenario
    )

    probs = pipeline_metrics["payments"]["scores"]
    probs["brier_reference"] = brier_reference(test_df["is_fraud"], probs["brier"], splits["train"]["is_fraud"].mean())
    pipeline_metrics["measurement"] = {
        "transport": "MCP stdio" if USE_REAL_MCP else "local functions",
        "detector": "deterministic", "critic": "gemini" if use_llm_critic else "deterministic",
        "scope": "sequential replay; model training, session startup and HTTP excluded",
        "percentile_method": "linear", "units": "milliseconds",
    }
    per_txn_df = pd.DataFrame(per_txn)
    recall_gap_analysis = decompose_recall_gap(model, test_df, per_txn_df)

    report = {
        "dataset_manifest": _load_manifest(),
        "train_val_test_sizes": {k: len(v) for k, v in splits.items()},
        "is_subset_run": is_subset_run,
        "requested_subset_size": test_subset_size if is_subset_run else None,
        "model_backend": model.backend,
        "baseline_only": baseline_metrics,
        "aegis_swarm_pipeline": pipeline_metrics,
        "recall_gap_analysis": recall_gap_analysis,
    }

    RESULTS_DIR.mkdir(exist_ok=True)
    report_filename = "evaluation_report_SUBSET.json" if is_subset_run else "evaluation_report.json"
    csv_filename = "per_transaction_results_SUBSET.csv" if is_subset_run else "per_transaction_results.csv"
    csv_bytes = per_txn_df.to_csv(index=False).encode()
    report["transaction_csv_sha256"] = hashlib.sha256(csv_bytes).hexdigest()
    for name, data in ((csv_filename, csv_bytes), (report_filename, json.dumps(report, indent=2, allow_nan=False).encode())):
        with NamedTemporaryFile(dir=RESULTS_DIR, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            temporary.write_bytes(data)
            os.replace(temporary, RESULTS_DIR / name)
        finally:
            temporary.unlink(missing_ok=True)
    print(f"Report written: {RESULTS_DIR / report_filename}", flush=True)

    return report


def _load_manifest() -> dict:
    manifest_path = Path(__file__).parent.parent.parent / "data" / "dataset_manifest.json"
    if manifest_path.exists():
        with open(manifest_path) as f:
            return json.load(f)
    return {}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", nargs="?", default="logistic_regression",
                        choices=["logistic_regression", "dev_hist_gb", "xgboost"])
    parser.add_argument("--llm-critic", action="store_true")
    parser.add_argument("--subset", type=int)
    parser.add_argument("--scenario-json", type=Path)
    args = parser.parse_args()
    scenario = LossScenario(**json.loads(args.scenario_json.read_text())) if args.scenario_json else None
    report = run_full_evaluation(args.backend, args.llm_critic, args.subset, scenario)
    print(json.dumps(report, indent=2, allow_nan=False))
