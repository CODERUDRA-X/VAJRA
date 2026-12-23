# FILE: tests/test_autonomous_arena.py

"""
VAJRA defensive regression tests.

Run:
    python -m pytest tests/test_autonomous_arena.py -q

Fast tests only:
    python -m pytest tests/test_autonomous_arena.py -q \
        -k "not integration"
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.policy.gate import (
    ATO_GUARD_ENV,
    STEP_UP_FRICTION_COST_INR,
    ato_guard_enabled,
    decide,
    requires_ato_step_up,
)

from scripts import autonomous_redteam_arena as arena


@pytest.fixture
def low_risk_inputs():
    txn = SimpleNamespace(
        transaction_id="guard_regression_txn",
        customer_id="guard_regression_customer",
        amount_inr=38_000.0,
        new_device=True,
        geo_mismatch=True,
        is_fraud=None,
    )

    detector = SimpleNamespace(
        transaction_id=txn.transaction_id,
        risk_level="LOW",
        risk_score=0.20,
    )

    critic = SimpleNamespace(
        transaction_id=txn.transaction_id,
        verdict="CONFIRM",
        recommended_adjustment="LOW",
        counter_evidence=[],
    )

    evidence = SimpleNamespace(
        transaction_id=txn.transaction_id,
        customer_id=txn.customer_id,
        contradicting_fraud_signals=[],
    )

    return txn, detector, critic, evidence


@pytest.fixture(scope="module")
def integration_report():
    """Run the full integration benchmark once per test module."""
    before = arena.csv_hashes()

    assert before, "Expected existing repository data/*.csv files"

    try:
        report = arena.run_arena(
            seed=arena.SEED,
        )
    finally:
        after = arena.csv_hashes()

        assert after == before, (
            "The defensive arena modified repository CSV data"
        )

    return report


def test_guard_disabled_by_default(
    monkeypatch,
    low_risk_inputs,
):
    monkeypatch.delenv(
        ATO_GUARD_ENV,
        raising=False,
    )

    assert ato_guard_enabled() is False

    result = decide(*low_risk_inputs)

    assert result.action == "ALLOW"
    assert result.triggered_rule == "R1_LOW_ALLOW"
    assert "ATO_GUARD" not in result.reasoning


@pytest.mark.parametrize(
    "value",
    ["true", "TRUE", "1", "yes", "on", " True "],
)
def test_guard_environment_enabled(
    monkeypatch,
    value,
):
    monkeypatch.setenv(
        ATO_GUARD_ENV,
        value,
    )

    assert ato_guard_enabled() is True


@pytest.mark.parametrize(
    "value",
    ["false", "FALSE", "0", "no", "off", ""],
)
def test_guard_environment_disabled(
    monkeypatch,
    value,
):
    monkeypatch.setenv(
        ATO_GUARD_ENV,
        value,
    )

    assert ato_guard_enabled() is False


def test_invalid_guard_configuration_rejected(
    monkeypatch,
):
    monkeypatch.setenv(
        ATO_GUARD_ENV,
        "configuration-error",
    )

    with pytest.raises(ValueError):
        ato_guard_enabled()


def test_guard_explicit_parameter_precedence(
    monkeypatch,
    low_risk_inputs,
):
    monkeypatch.setenv(
        ATO_GUARD_ENV,
        "true",
    )

    baseline = decide(
        *low_risk_inputs,
        ato_guard=False,
    )

    hardened = decide(
        *low_risk_inputs,
        ato_guard=True,
    )

    assert baseline.action == "ALLOW"
    assert hardened.action == "STEP_UP"


def test_guard_protects_documented_policy_case(
    low_risk_inputs,
):
    txn, detector, critic, evidence = low_risk_inputs

    assert requires_ato_step_up(txn)

    original = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=False,
    )

    hardened = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=True,
    )

    assert original.action == "ALLOW"
    assert hardened.action == "STEP_UP"

    assert hardened.triggered_rule == "R3_MEDIUM_STEP_UP"

    assert "ATO_GUARD" in hardened.reasoning
    assert "R1_LOW_ALLOW" in hardened.reasoning

    assert (
        hardened.final_risk_score
        == original.final_risk_score
        == detector.risk_score
    )

    assert hardened.estimated_cost_inr == 0.0


def test_guard_preserves_known_device_decision(
    low_risk_inputs,
):
    txn, detector, critic, evidence = low_risk_inputs

    txn.new_device = False

    baseline = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=False,
    )

    hardened = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=True,
    )

    assert not requires_ato_step_up(txn)

    assert hardened.action == baseline.action
    assert hardened.triggered_rule == baseline.triggered_rule
    assert hardened.reasoning == baseline.reasoning


def test_guard_preserves_matching_geography_decision(
    low_risk_inputs,
):
    txn, detector, critic, evidence = low_risk_inputs

    txn.geo_mismatch = False

    baseline = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=False,
    )

    hardened = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=True,
    )

    assert not requires_ato_step_up(txn)

    assert hardened.action == baseline.action
    assert hardened.triggered_rule == baseline.triggered_rule


def test_guard_applies_at_declared_minimum(
    low_risk_inputs,
):
    txn, detector, critic, evidence = low_risk_inputs

    txn.amount_inr = 25_000.0

    assert requires_ato_step_up(txn)

    result = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=True,
    )

    assert result.action == "STEP_UP"


def test_guard_works_with_original_minimal_subject(
    low_risk_inputs,
):
    txn, detector, critic, evidence = low_risk_inputs

    minimal = SimpleNamespace(
        transaction_id=txn.transaction_id,
        customer_id=txn.customer_id,
        is_fraud=None,
    )

    assert not requires_ato_step_up(minimal)

    result = decide(
        minimal,
        detector,
        critic,
        evidence,
        ato_guard=True,
    )

    assert result.action == "ALLOW"


def test_guard_cannot_be_relaxed_by_medium_deescalation(
    low_risk_inputs,
):
    txn, detector, critic, evidence = low_risk_inputs

    detector.risk_level = "MEDIUM"
    detector.risk_score = 0.45

    critic.verdict = "CHALLENGE"
    critic.recommended_adjustment = "LOW"

    evidence.contradicting_fraud_signals = [
        "verified_evidence_record"
    ]

    critic.counter_evidence = [
        "verified_evidence_record"
    ]

    baseline = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=False,
    )

    hardened = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=True,
    )

    assert baseline.action == "ALLOW"

    assert (
        baseline.triggered_rule
        == "R2_MEDIUM_ALLOW_CONFIRMED_LOW"
    )

    assert hardened.action == "STEP_UP"
    assert "ATO_GUARD" in hardened.reasoning


@pytest.mark.parametrize(
    "level,score,verdict,expected_action",
    [
        ("MEDIUM", 0.45, "CONFIRM", "STEP_UP"),
        ("HIGH", 0.70, "CONFIRM", "BLOCK"),
        ("HIGH", 0.70, "INSUFFICIENT_EVIDENCE", "REVIEW"),
        ("CRITICAL", 0.93, "CONFIRM", "BLOCK"),
        (
            "CRITICAL",
            0.93,
            "INSUFFICIENT_EVIDENCE",
            "REVIEW",
        ),
    ],
)
def test_guard_never_weakens_existing_intervention(
    low_risk_inputs,
    level,
    score,
    verdict,
    expected_action,
):
    txn, detector, critic, evidence = low_risk_inputs

    detector.risk_level = level
    detector.risk_score = score

    critic.verdict = verdict
    critic.recommended_adjustment = level

    baseline = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=False,
    )

    hardened = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=True,
    )

    assert baseline.action == expected_action
    assert hardened.action == expected_action

    assert hardened.triggered_rule == baseline.triggered_rule
    assert hardened.reasoning == baseline.reasoning

    assert "ATO_GUARD" not in hardened.reasoning


@pytest.mark.parametrize(
    "label",
    [0, 1],
)
def test_step_up_cost_recomputed(
    low_risk_inputs,
    label,
):
    txn, detector, critic, evidence = low_risk_inputs

    txn.is_fraud = label

    hardened = decide(
        txn,
        detector,
        critic,
        evidence,
        ato_guard=True,
    )

    assert hardened.action == "STEP_UP"

    assert (
        hardened.estimated_cost_inr
        == STEP_UP_FRICTION_COST_INR
    )


def test_detector_identity_validation_preserved(
    low_risk_inputs,
):
    txn, detector, critic, evidence = low_risk_inputs

    detector.transaction_id = "different_transaction"

    with pytest.raises(
        ValueError,
        match="different transactions",
    ):
        decide(
            txn,
            detector,
            critic,
            evidence,
            ato_guard=True,
        )


def test_evidence_identity_validation_preserved(
    low_risk_inputs,
):
    txn, detector, critic, evidence = low_risk_inputs

    evidence.customer_id = "different_customer"

    with pytest.raises(
        ValueError,
        match="Evidence identity mismatch",
    ):
        decide(
            txn,
            detector,
            critic,
            evidence,
            ato_guard=True,
        )


def test_invalid_explicit_guard_type_rejected(
    low_risk_inputs,
):
    with pytest.raises(TypeError):
        decide(
            *low_risk_inputs,
            ato_guard="true",
        )


def test_fixed_policy_contract_matrix():
    report = arena.run_policy_contracts()

    assert report["total"] == 60
    assert report["passed"] == 60
    assert report["all_passed"] is True

    assert len(report["cases"]) == 60

    for record in report["cases"]:
        assert record["passed"]
        assert all(record["checks"].values())


def test_policy_contracts_are_deterministic():
    first = arena.run_policy_contracts()
    second = arena.run_policy_contracts()

    assert first == second


def test_wire_validation_contracts():
    results = arena.run_validation_contracts()

    assert len(results) == 4

    observed = {
        item["name"]: item
        for item in results
    }

    expected = {
        "detector_empty_signal_list": "invalid_output",
        "detector_duplicate_signal": "unsupported_signals",
        "critic_duplicate_citation": "inconsistent_review",
        "critic_empty_reasoning": "invalid_output",
    }

    assert set(observed) == set(expected)

    for name, expected_reason in expected.items():
        result = observed[name]

        assert result["passed"], result
        assert result["fallback_safe"]
        assert result["execution_mode"] == "fallback"
        assert result["observed_reason"] == expected_reason
        assert result["wire_calls"] == 1


def test_validation_environment_restored(
    monkeypatch,
):
    import os

    monkeypatch.setenv(
        "GEMINI_API_KEY",
        "original-test-value",
    )

    arena.run_validation_contracts()

    assert (
        os.environ["GEMINI_API_KEY"]
        == "original-test-value"
    )


def test_csv_hash_helper_detects_changes(
    tmp_path,
):
    data = tmp_path / "data"
    data.mkdir()

    csv_file = data / "example.csv"

    csv_file.write_text(
        "id,value\n1,100\n",
        encoding="utf-8",
    )

    first = arena.csv_hashes(tmp_path)

    csv_file.write_text(
        "id,value\n1,200\n",
        encoding="utf-8",
    )

    second = arena.csv_hashes(tmp_path)

    assert first != second


def test_csv_hash_helper_detects_added_files(
    tmp_path,
):
    data = tmp_path / "data"
    data.mkdir()

    before = arena.csv_hashes(tmp_path)

    (data / "new.csv").write_text(
        "id\n1\n",
        encoding="utf-8",
    )

    after = arena.csv_hashes(tmp_path)

    assert before != after


def test_report_json_write(
    tmp_path,
):
    destination = tmp_path / "reports" / "report.json"

    sample = {
        "suite": "defensive-test",
        "summary": {
            "all_passed": True,
        },
    }

    arena.write_report(
        sample,
        destination,
    )

    assert destination.exists()

    assert (
        json.loads(destination.read_text(encoding="utf-8"))
        == sample
    )


def test_report_rejects_repository_data_directory():
    destination = (
        arena.ROOT
        / "data"
        / "unauthorized_report.json"
    )

    with pytest.raises(ValueError):
        arena.write_report(
            {"test": True},
            destination,
        )


def test_integration_documented_case_is_protected(
    integration_report,
):
    integration = integration_report["integration"]

    baseline = integration["baseline"]["known_regression"]
    hardened = integration["hardened"]["known_regression"]

    assert hardened["action"] in {
        "STEP_UP",
        "REVIEW",
        "BLOCK",
    }

    if baseline["action"] == "ALLOW":
        assert hardened["action"] == "STEP_UP"
        assert hardened["guard_applied"] is True
    else:
        assert hardened["action"] == baseline["action"]


def test_integration_legitimate_cohort(
    integration_report,
):
    integration = integration_report["integration"]

    baseline = integration["baseline"][
        "legitimate_cohort"
    ]

    hardened = integration["hardened"][
        "legitimate_cohort"
    ]

    assert baseline["size"] == 30
    assert hardened["size"] == 30

    assert hardened["false_block_rate_pct"] == 0.0
    assert hardened["actions"]["BLOCK"] == 0

    assert integration["legitimate_actions_changed"] == 0

    assert (
        baseline["friction_rate_pct"]
        == hardened["friction_rate_pct"]
    )


def test_integration_verified_mcp_evidence(
    integration_report,
):
    integration = integration_report["integration"]

    for mode in ("baseline", "hardened"):
        evaluation = integration[mode]

        records = [
            evaluation["known_regression"],
            *evaluation["legitimate_records"],
        ]

        assert len(records) == 31

        for record in records:
            assert (
                record["point_in_time_status"]
                == "verified"
            )

            assert record["healthy_mcp_tools"] == 5


def test_integration_pipeline_execution_count(
    integration_report,
):
    environment = integration_report["integration"][
        "environment"
    ]

    assert environment["transport"] == "asgi"
    assert environment["shadow_mode"] is True

    assert environment["pipeline_calls"] == 62

    assert environment["provider_calls"]["detector"] > 0
    assert environment["provider_calls"]["critic"] > 0


def test_integration_csv_integrity(
    integration_report,
):
    integrity = integration_report["csv_integrity"]

    assert integrity["unchanged"] is True
    assert integrity["files_checked"] > 0

    assert integrity["sha256"] == arena.csv_hashes()


def test_integration_report_is_serializable(
    integration_report,
    tmp_path,
):
    destination = (
        tmp_path
        / "autonomous_arena_report.json"
    )

    arena.write_report(
        integration_report,
        destination,
    )

    loaded = json.loads(
        destination.read_text(encoding="utf-8")
    )

    assert loaded == integration_report


def test_integration_scorecard_rendering(
    integration_report,
):
    output = arena.render(integration_report)

    assert "BEFORE VS AFTER HARDENING" in output
    assert "STRUCTURED-OUTPUT VALIDATION CONTRACTS" in output
    assert "False-block rate" in output
    assert "CSV integrity" in output


def test_integration_summary(
    integration_report,
):
    assert integration_report["summary"]["all_passed"], (
        integration_report["integration"]["checks"]
    )