"""Chronological ULB creditcard.csv benchmark with the deployed AEGIS gate."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from time import perf_counter_ns
from urllib.request import urlopen

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agents.detector import score_to_level
from app.policy.gate import decide
from app.schemas.evidence import CriticReview
from app.schemas.risk import DetectorOutput
from app.services.payment_metrics import LossScenario, brier_reference, latency_summary, payment_metrics, score_metrics

PUBLIC_URL = "https://storage.googleapis.com/download.tensorflow.org/data/creditcard.csv"
SAMPLE_URL = ("https://raw.githubusercontent.com/avrulesyou/assignment4-unsupervised_deep_learning/"
              "d05055d48df19f7d0feb51b06314319c9349bb4a/creditcard_sample.csv")
SAMPLE_SHA = "0eff5c0edab2ce3b58e6981a920311b578c8643572ea7acf5f0826393de809a2"
FEATURES = [f"V{i}" for i in range(1, 29)] + ["Amount"]


@dataclass
class Authorization:
    transaction_id: str
    customer_id: str = ""  # Unavailable, never used as a lookup key.
    is_fraud: int | None = None  # Evaluation joins outcomes only after deciding.


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url, destination, expected):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if expected and checksum(destination) != expected:
            raise ValueError("Cached file checksum mismatch")
        return
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        temporary = Path(output.name)
    try:
        with urlopen(url, timeout=90) as source, temporary.open("wb") as output:
            shutil.copyfileobj(source, output)
        if expected and checksum(temporary) != expected:
            raise ValueError("Downloaded file checksum mismatch")
        read_input(temporary)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def read_input(path):
    cols = ["Time", *FEATURES, "Class"]
    with path.open(encoding="utf-8-sig") as stream:
        import csv
        header = next(csv.reader(stream), [])
        if len(header) != len(set(header)) or not set(cols) <= set(header):
            raise ValueError("Expected ULB Time, V1 through V28, Amount and Class")
    data = pd.read_csv(path, usecols=cols).apply(pd.to_numeric, errors="raise")
    if (not np.isfinite(data.to_numpy()).all() or not data.Class.isin([0, 1]).all()
            or (data[["Time", "Amount"]] < 0).any().any()):
        raise ValueError("Invalid elapsed time, amount, label or PCA feature")
    data["source_row"] = np.arange(len(data)) + 2
    return data.sort_values("Time", kind="stable").reset_index(drop=True)


def split_time(data):
    if len(data) < 10:
        raise ValueError("Need at least ten rows for chronological replay")
    first, second = data.Time.iloc[[int(.70 * len(data)), int(.85 * len(data))]]
    train = data[data.Time < first]
    val = data[(data.Time >= first) & (data.Time < second)]
    test = data[data.Time >= second]
    if train.Class.nunique() != 2 or val.empty or test.empty:
        raise ValueError("Time-separated splits require two training classes and nonempty later windows")
    return train, val, test


def benchmark(path, currency="source_units", scenario=None):
    data = read_input(path)
    train, val, test = split_time(data)
    model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, random_state=42))
    model.fit(train[FEATURES].to_numpy(), train.Class)
    validation = score_metrics(val.Class, model.predict_proba(val[FEATURES].to_numpy())[:, 1])
    records = []
    for row, values in zip(test.itertuples(index=False), test[FEATURES].to_numpy()):
        start = perf_counter_ns()
        score = float(model.predict_proba(values.reshape(1, -1))[0, 1])
        scored = perf_counter_ns()
        subject = Authorization(f"ulb-row-{row.source_row}")
        tier = score_to_level(score)
        detector = DetectorOutput(transaction_id=subject.transaction_id, risk_score=score, risk_level=tier,
                                  signals=[], fraud_hypothesis="ULB PCA logistic-regression score",
                                  model_source="ulb_logistic_regression")
        critic = CriticReview(transaction_id=subject.transaction_id, verdict="INSUFFICIENT_EVIDENCE",
                              recommended_adjustment=tier, counter_evidence=[],
                              supporting_evidence_acknowledged=[],
                              critic_reasoning="No customer, device, or dispute history in this source.")
        prepared = perf_counter_ns()
        decision = decide(subject, detector, critic)
        end = perf_counter_ns()
        records.append(dict(transaction_id=subject.transaction_id, elapsed_seconds=row.Time, amount=row.Amount,
                            is_fraud=int(row.Class), risk_score=score, action=decision.action,
                            triggered_rule=decision.triggered_rule, latency_ms_baseline=(scored-start)/1e6,
                            latency_ms_contracts=(prepared-scored)/1e6, latency_ms_policy=(end-prepared)/1e6,
                            latency_ms_replay=(end-start)/1e6))
    frame = pd.DataFrame(records)
    metrics = payment_metrics(frame, currency, scenario)
    metrics["scores"]["brier_reference"] = brier_reference(test.Class, metrics["scores"]["brier"], train.Class.mean())
    return dict(input_sha256=checksum(path), input_rows=len(data),
                mode="ULB native features + AEGIS gate with unavailable evidence",
                feature_columns=FEATURES, validation_scores=validation,
                splits={key: dict(n=len(part), fraud=int(part.Class.sum()),
                                  min_time=float(part.Time.min()), max_time=float(part.Time.max()))
                        for key, part in (("train",train),("validation",val),("test",test))},
                payments=metrics, latency_ms=latency_summary(frame)), frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--csv", type=Path)
    inputs.add_argument("--download", choices=["full", "sample"])
    parser.add_argument("--cache", type=Path, default=Path.home()/".cache"/"aegis")
    parser.add_argument("--expected-sha256")
    parser.add_argument("--currency", default="source_units")
    parser.add_argument("--scenario-json", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    expected = args.expected_sha256
    path = args.csv
    if args.download:
        sample = args.download == "sample"
        path = args.cache / ("creditcard_sample.csv" if sample else "creditcard.csv")
        if sample and expected and expected != SAMPLE_SHA:
            parser.error("Sample checksum differs from pinned source")
        expected = SAMPLE_SHA if sample else expected
        download(SAMPLE_URL if sample else PUBLIC_URL, path, expected)
    if expected and checksum(path) != expected:
        parser.error("Input checksum mismatch")
    scenario = LossScenario(**json.loads(args.scenario_json.read_text())) if args.scenario_json else None
    report, rows = benchmark(path, args.currency, scenario)
    report["source"] = SAMPLE_URL if report["input_sha256"] == SAMPLE_SHA else (PUBLIC_URL if args.download == "full" else "user-supplied file")
    args.out.mkdir(parents=True, exist_ok=True)
    rows.to_csv(args.out/"transactions.csv", index=False)
    (args.out/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n")
    print(f"Evaluated {len(rows)} holdout rows. Report: {args.out/'report.json'}")


if __name__ == "__main__":
    main()
