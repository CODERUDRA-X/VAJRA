import csv
import hashlib
import importlib.util
import itertools
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import main as app_main
from app.agents.detector import score_to_level
from app.integrations import razorpay_webhook as rzp
from app.schemas.evidence import EvidencePacket
from app.schemas.risk import DetectorOutput
from app.schemas.transaction import Transaction
from app.services.merchant import scoped_id
from app.services.risk_engine import _rule_based_critic_fallback

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("redteam_attacker", ROOT / "scripts" / "redteam_attacker.py")
rt = importlib.util.module_from_spec(_spec)
sys.modules["redteam_attacker"] = rt
_spec.loader.exec_module(rt)

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def repo_data_fingerprint():
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT / "data").glob("*.csv"))}


def by_id(scorecard):
    return {s["id"]: s for s in scorecard["scenarios"] + scorecard["info_probes"]}


# ---------------------------------------------------------------- ledger: derived, point-in-time snapshots

def test_ledger_derives_velocity_windows_exactly():
    ledger = rt.Ledger()
    ledger.open_account("c", T0 - timedelta(days=40))
    for key, offset, ok in (("far", timedelta(hours=24), True), ("edge", timedelta(hours=1), True),
                            ("inside", timedelta(minutes=59, seconds=59), False), ("recent", timedelta(seconds=5), False)):
        ledger.add("c", key, T0 - offset, 10.0, "card", "dev-1", ok=ok)
    snapshot = ledger.add("c", "target", T0, 99.0, "card", "dev-2")
    # exactly one hour old and exactly 24 hours old fall outside the open windows
    assert snapshot["velocity_1h"] == 2 and snapshot["velocity_24h"] == 3
    assert snapshot["failed_attempts_prior"] == 2 and snapshot["prior_successful_txns"] == 2
    assert snapshot["known_device_count"] == 1 and snapshot["new_device"] is True
    assert snapshot["account_age_days"] == 40


def test_ledger_rejects_bad_events():
    ledger = rt.Ledger()
    ledger.open_account("c", T0 - timedelta(days=5))
    ledger.add("c", "k1", T0, 1.0, "card", "d")
    with pytest.raises(ValueError):
        ledger.add("c", "k1", T0 + timedelta(seconds=1), 1.0, "card", "d")  # duplicate key
    with pytest.raises(ValueError):
        ledger.add("c", "k2", T0, 1.0, "card", "d")  # not strictly later
    with pytest.raises(ValueError):
        ledger.add("c", "k3", datetime(2026, 12, 2), 1.0, "card", "d")  # naive timestamp
    with pytest.raises(ValueError):
        ledger.add("c", "k4", T0 - timedelta(days=9), 1.0, "card", "d")  # before the account existed


def test_ledger_csv_is_scoped_utc_and_label_free(tmp_path):
    ledger, targets, cohort = rt.build_all(cohort_size=3)
    count = ledger.write(tmp_path / "transactions.csv")
    with (tmp_path / "transactions.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == count and list(rows[0]) == list(rt.LEDGER_COLUMNS)
    assert "is_fraud" not in rows[0]
    assert all(r["transaction_id"].startswith("merchant.") and r["customer_id"].startswith("merchant.") for r in rows)
    assert all(r["timestamp"].endswith("Z") for r in rows)
    assert len({r["transaction_id"] for r in rows}) == len(rows)
    target = targets["A"]
    assert any(r["transaction_id"] == scoped_id(rt.MERCHANT, target.payment_id) and r["velocity_1h"] == "6" for r in rows)


def test_scenario_snapshots_match_the_documented_stories():
    _, targets, cohort = rt.build_all(cohort_size=24)
    a, b, quiet, c, d = (targets[k] for k in ("A", "B", "B2", "C", "D"))
    assert (a.snapshot["velocity_1h"], a.snapshot["failed_attempts_prior"], a.snapshot["account_age_days"],
            a.snapshot["known_device_count"], a.snapshot["new_device"]) == (6, 3, 2, 1, True)
    assert (b.snapshot["account_age_days"], b.snapshot["known_device_count"], b.snapshot["prior_chargebacks"],
            b.snapshot["velocity_1h"], b.snapshot["velocity_24h"], b.snapshot["failed_attempts_prior"]) == (600, 3, 0, 2, 8, 1)
    assert b.ts.astimezone(rt.IST).hour == 0 and b.snapshot["new_device"] and b.snapshot["geo_mismatch"]
    assert (quiet.snapshot["velocity_1h"], quiet.snapshot["velocity_24h"]) == (0, 0)
    assert not c.snapshot["new_device"] and c.snapshot["velocity_24h"] == 1 and c.snapshot["account_age_days"] == 300
    assert len(cohort) == 24 and not any(m.snapshot["new_device"] or m.snapshot["geo_mismatch"] for m in cohort)
    assert d.amount == 2499.0
    # B's amount must sit inside the investigator's "consistent with history" band (0.3x to 2.5x)
    ledger = rt.Ledger()
    rt.build_attack_b(ledger)
    amounts = [float(r["amount_inr"]) for r in ledger.rows[:-1]]
    assert 0.3 <= 38000.0 / (sum(amounts) / len(amounts)) <= 2.5


def test_cohort_is_deterministic_for_a_seed():
    first = [(m.payment_id, m.amount, m.method, m.snapshot) for m in rt.build_all(8, seed=7)[2]]
    again = [(m.payment_id, m.amount, m.method, m.snapshot) for m in rt.build_all(8, seed=7)[2]]
    other = [(m.payment_id, m.amount, m.method, m.snapshot) for m in rt.build_all(8, seed=8)[2]]
    assert first == again and first != other


# ---------------------------------------------------------------- webhook builder and critic stand-in

def test_webhook_event_is_exact_paise_signed_and_pii_free():
    _, targets, _ = rt.build_all(cohort_size=0)
    body = rt.razorpay_event(targets["A"])
    entity = json.loads(body)["payload"]["payment"]["entity"]
    assert entity["amount"] == 4_900_000 and entity["created_at"] == int(targets["A"].ts.timestamp())
    assert rt.razorpay_event(targets["A"], amount_inr=1234.56) and \
        json.loads(rt.razorpay_event(targets["A"], amount_inr=1234.56))["payload"]["payment"]["entity"]["amount"] == 123456
    assert entity["notes"]["vajra_velocity_1h"] == "6" and entity["notes"]["vajra_new_device"] == "true"
    assert not {"email", "contact", "vpa"} & set(entity)
    assert rzp.verify_signature(rt.WEBHOOK_SECRET, body, rt.sign(rt.WEBHOOK_SECRET, body))
    txn, defaulted = rzp.map_event(json.loads(body))
    assert defaulted == [] and txn.velocity_1h == 6 and txn.account_age_days == 2


def _packet(n_support, n_contra):
    return EvidencePacket(transaction_id="t", customer_id="c", account_age_days=None, prior_successful_txns=None,
                          prior_chargebacks=None, known_device_count=None, is_new_device=False, velocity_1h=None,
                          velocity_24h=None, customer_avg_amount=None, customer_txn_count_seen=None,
                          has_chargeback_history=None,
                          supporting_fraud_signals=[f"for {i}" for i in range(n_support)],
                          contradicting_fraud_signals=[f"against {i}" for i in range(n_contra)])


@pytest.mark.parametrize("tier,n_support,n_contra",
                         list(itertools.product(rt.LEVELS, range(0, 7), range(0, 7))))
def test_stand_in_critic_matches_the_repo_dev_critic(tier, n_support, n_contra):
    score = {"LOW": 0.1, "MEDIUM": 0.4, "HIGH": 0.7, "CRITICAL": 0.9}[tier]
    txn = Transaction(transaction_id="t", customer_id="c", amount_inr=10.0, payment_method="card", hour_of_day=1,
                      velocity_1h=0, velocity_24h=0, new_device=False, geo_mismatch=False,
                      billing_shipping_mismatch=False, failed_attempts_prior=0, account_age_days=1,
                      prior_successful_txns=0, prior_chargebacks=0, known_device_count=0)
    detector = DetectorOutput(transaction_id="t", risk_score=score, risk_level=score_to_level(score), signals=["s"],
                              fraud_hypothesis="h", model_source="test")
    evidence = _packet(n_support, n_contra)
    repo = _rule_based_critic_fallback(txn, detector, evidence)
    verdict, adjusted = rt.critic_rule(tier, evidence.supporting_fraud_signals, evidence.contradicting_fraud_signals)
    if repo.verdict == "CHALLENGE" and repo.recommended_adjustment == tier:
        # critic.py rejects a CHALLENGE that does not move the tier, so the stand-in says CONFIRM instead
        assert (verdict, adjusted) == ("CONFIRM", tier)
    else:
        assert (verdict, adjusted) == (repo.verdict, repo.recommended_adjustment)


# ---------------------------------------------------------------- end to end (real model, MCP stdio, gate)

@pytest.fixture(scope="module")
def first_run():
    before = repo_data_fingerprint()
    scorecard = rt.run_redteam(transport="auto")
    assert repo_data_fingerprint() == before, "the simulator must not touch repo CSVs"
    return scorecard


def test_run_is_isolated_offline_and_labels_its_critic(first_run):
    env = first_run["environment"]
    assert env["transport"] in {"http", "asgi"} and env["network"].startswith("none")
    assert "NOT an LLM" in env["critic_mode"] or "not an LLM" in env["critic_mode"]
    assert env["stand_in_calls"]["critic"] >= 4 and env["stand_in_calls"]["detector"] >= 4
    assert first_run["summary"] == {"scored_scenarios": 4, "passed": 4, "all_passed": True}
    assert [s["id"] for s in first_run["scenarios"]] == ["A", "B", "C", "D"]
    assert [s["id"] for s in first_run["info_probes"]] == ["B2"] and first_run["info_probes"][0]["scored"] is False


def test_attack_a_penny_drop_drain_is_caught_by_mcp_and_escalated(first_run):
    a = by_id(first_run)["A"]
    det = a["deterministic"]
    assert a["passed"] and a["actual"] in {"REVIEW", "BLOCK"}
    assert det["point_in_time_status"] == "verified" and set(det["tool_status"].values()) == {"success"}
    assert det["mcp_velocity_1h"] == 6 and det["mcp_known_device_count"] == 1
    assert any("attempts in the last hour (retrieved via MCP)" in s for s in det["supporting_signals"])
    assert any("new device AND customer has historically used very few devices" in s for s in det["supporting_signals"])
    assert det["execution_mode"] == "shadow" and det["enforcement_action"] is None


def test_attack_b_vip_takeover_steps_up_through_r4_not_a_blind_block(first_run):
    b = by_id(first_run)["B"]
    det = b["deterministic"]
    assert b["passed"] and b["actual"] == "STEP_UP" and b["triggered_rule"] == "R4_HIGH_CRITIC_CHALLENGE_STRONG"
    assert det["detector_tier"] == "HIGH" and det["critic_verdict"] == "CHALLENGE" and det["critic_adjustment"] == "MEDIUM"
    cited = set(det["critic_counter_evidence"])
    assert len(cited) >= 2 and cited <= set(det["contradicting_signals"])
    assert det["mcp_account_age_days"] == 600 and det["point_in_time_status"] == "verified"


def test_baseline_c_repeat_buyer_is_allowed_with_zero_false_blocks(first_run):
    c = by_id(first_run)["C"]
    cohort = c["deterministic"]["cohort"]
    assert c["passed"] and c["actual"].startswith("ALLOW") and c["triggered_rule"] == "R1_LOW_ALLOW"
    assert cohort["size"] == 24 and cohort["false_block_rate"] == 0.0
    assert set(cohort["actions"]) <= {"ALLOW", "STEP_UP", "REVIEW"}


def test_attack_d_eight_thread_race_is_byte_identical_and_tamper_conflicts(first_run):
    d = by_id(first_run)["D"]
    det = d["deterministic"]
    assert d["passed"]
    assert det["statuses"] == [200] * 8 and det["byte_identical"] is True and det["tamper_status"] == 409
    assert det["replayed_flags"] == ["false"] + ["true"] * 7 and det["pipeline_runs"] == 1
    assert d["timing"]["transport_threads"] == 8


def test_blind_spot_probe_is_reported_but_never_scored(first_run):
    probe = by_id(first_run)["B2"]
    assert probe["scored"] is False and probe["actual"] == "ALLOW"
    assert probe["deterministic"]["detector_tier"] == "LOW"


def test_cli_prints_the_scorecard_saves_json_and_is_deterministic(first_run, tmp_path, capsys):
    out = tmp_path / "nested" / "redteam_scorecard.json"
    code = rt.main(["--transport", "asgi", "--out", str(out)])
    printed = capsys.readouterr().out
    assert code == 0
    assert "VAJRA ADVERSARIAL SURVIVAL SCORECARD" in printed and printed.count("PASS") == 4
    assert all(col in printed for col in ("Scenario", "Expected", "Actual", "Triggered Rule", "MCP Tools Used", "ms", "Result"))
    printed.encode("ascii")  # safe for legacy Windows consoles
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["summary"]["all_passed"] is True
    assert rt.verdict_fingerprint(saved) == rt.verdict_fingerprint(first_run)  # same verdicts across runs/transports


@pytest.mark.skipif(app_main.MODEL_PATH.exists(), reason="a trusted model artifact pins the backend")
def test_verdicts_hold_on_the_other_model_backend():
    scorecard = rt.run_redteam(backend="dev_hist_gb", transport="asgi", info_probe=False, cohort_size=6)
    assert scorecard["environment"]["backend"] == "dev_hist_gb"
    assert scorecard["summary"]["all_passed"] is True and scorecard["info_probes"] == []
    assert by_id(scorecard)["B"]["triggered_rule"] == "R4_HIGH_CRITIC_CHALLENGE_STRONG"
