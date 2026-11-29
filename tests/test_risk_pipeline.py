"""Pipeline regressions using real Pydantic and the installed MCP transport."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from types import SimpleNamespace

from app.schemas.transaction import Transaction  # noqa: E402
from app.schemas.risk import DetectorOutput  # noqa: E402
from app.schemas.evidence import CriticReview  # noqa: E402
from app.agents.detector import score_to_level  # noqa: E402
from app.policy.gate import decide  # noqa: E402
from app.services.data_split import load_splits  # noqa: E402
from app.models.baseline import train_baseline, predict_risk, evaluate_model  # noqa: E402
from app.services.risk_engine import run_pipeline  # noqa: E402


def _make_txn(**overrides) -> Transaction:
    defaults = dict(
        transaction_id="TXN_TEST", customer_id="CUST_TEST", amount_inr=1000.0,
        payment_method="card", hour_of_day=12, velocity_1h=0, velocity_24h=1,
        new_device=False, geo_mismatch=False, billing_shipping_mismatch=False,
        failed_attempts_prior=0, account_age_days=200, prior_successful_txns=10,
        prior_chargebacks=0, known_device_count=2, is_fraud=0,
    )
    defaults.update(overrides)
    return Transaction(**defaults)


def _make_detector(risk_level="HIGH", risk_score=0.7) -> DetectorOutput:
    return DetectorOutput(
        transaction_id="TXN_TEST", risk_score=risk_score, risk_level=risk_level,
        fraud_hypothesis="test", signals=["test signal"], model_source="test",
    )


def _make_critic(verdict="CONFIRM", adjustment="HIGH", n_counter=0) -> CriticReview:
    return CriticReview(
        transaction_id="TXN_TEST", verdict=verdict,
        counter_evidence=[f"counter {i}" for i in range(n_counter)],
        supporting_evidence_acknowledged=[], recommended_adjustment=adjustment,
        critic_reasoning="test reasoning",
    )


# ── score_to_level threshold tests ─────────────────────────────────────

def _observed(critic):
    return SimpleNamespace(transaction_id="TXN_TEST", customer_id="CUST_TEST", contradicting_fraud_signals=list(critic.counter_evidence))


def test_score_to_level_low():
    assert score_to_level(0.0) == "LOW"
    assert score_to_level(0.34) == "LOW"


def test_score_to_level_medium():
    assert score_to_level(0.35) == "MEDIUM"
    assert score_to_level(0.59) == "MEDIUM"


def test_score_to_level_high():
    assert score_to_level(0.60) == "HIGH"
    assert score_to_level(0.84) == "HIGH"


def test_score_to_level_critical():
    assert score_to_level(0.85) == "CRITICAL"
    assert score_to_level(1.0) == "CRITICAL"


# ── Policy Gate rule tests (all 9 rules) ────────────────────────────────

def test_low_always_allows():
    txn = _make_txn()
    d = _make_detector(risk_level="LOW", risk_score=0.1)
    c = _make_critic(verdict="CONFIRM", adjustment="LOW")
    result = decide(txn, d, c, _observed(c))
    assert result.action == "ALLOW"
    assert result.triggered_rule == "R1_LOW_ALLOW"


def test_medium_confirmed_low_by_critic_allows():
    txn = _make_txn()
    d = _make_detector(risk_level="MEDIUM", risk_score=0.4)
    c = _make_critic(verdict="CHALLENGE", adjustment="LOW", n_counter=1)
    result = decide(txn, d, c, _observed(c))
    assert result.action == "ALLOW"
    assert result.triggered_rule == "R2_MEDIUM_ALLOW_CONFIRMED_LOW"


def test_medium_default_steps_up():
    txn = _make_txn()
    d = _make_detector(risk_level="MEDIUM", risk_score=0.5)
    c = _make_critic(verdict="CONFIRM", adjustment="MEDIUM")
    result = decide(txn, d, c, _observed(c))
    assert result.action == "STEP_UP"
    assert result.triggered_rule == "R3_MEDIUM_STEP_UP"


def test_high_insufficient_evidence_reviews():
    txn = _make_txn()
    d = _make_detector(risk_level="HIGH", risk_score=0.7)
    c = _make_critic(verdict="INSUFFICIENT_EVIDENCE", adjustment="HIGH")
    result = decide(txn, d, c, _observed(c))
    assert result.action == "REVIEW"
    assert result.triggered_rule == "R5_HIGH_INSUFFICIENT_EVIDENCE"


def test_high_strong_challenge_steps_up():
    txn = _make_txn()
    d = _make_detector(risk_level="HIGH", risk_score=0.7)
    c = _make_critic(verdict="CHALLENGE", adjustment="MEDIUM", n_counter=2)
    result = decide(txn, d, c, _observed(c))
    assert result.action == "STEP_UP"
    assert result.triggered_rule == "R4_HIGH_CRITIC_CHALLENGE_STRONG"


def test_high_weak_challenge_still_blocks():
    """Only 1 counter-evidence item -- not enough to move off BLOCK."""
    txn = _make_txn()
    d = _make_detector(risk_level="HIGH", risk_score=0.7)
    c = _make_critic(verdict="CHALLENGE", adjustment="MEDIUM", n_counter=1)
    result = decide(txn, d, c, _observed(c))
    assert result.action == "BLOCK"
    assert result.triggered_rule == "R6_HIGH_CONFIRMED"


def test_high_confirmed_blocks():
    txn = _make_txn()
    d = _make_detector(risk_level="HIGH", risk_score=0.75)
    c = _make_critic(verdict="CONFIRM", adjustment="HIGH")
    result = decide(txn, d, c, _observed(c))
    assert result.action == "BLOCK"
    assert result.triggered_rule == "R6_HIGH_CONFIRMED"


def test_critical_insufficient_evidence_reviews():
    txn = _make_txn()
    d = _make_detector(risk_level="CRITICAL", risk_score=0.9)
    c = _make_critic(verdict="INSUFFICIENT_EVIDENCE", adjustment="CRITICAL")
    result = decide(txn, d, c, _observed(c))
    assert result.action == "REVIEW"
    assert result.triggered_rule == "R7_CRITICAL_INSUFFICIENT_EVIDENCE"


def test_critical_default_blocks():
    txn = _make_txn()
    d = _make_detector(risk_level="CRITICAL", risk_score=0.92)
    c = _make_critic(verdict="CONFIRM", adjustment="CRITICAL")
    result = decide(txn, d, c, _observed(c))
    assert result.action == "BLOCK"
    assert result.triggered_rule == "R8_CRITICAL_DEFAULT"


def test_critical_strong_challenge_reviews_not_allows():
    """
    Even with 3+ strong counter-evidence items at CRITICAL, the Policy
    Gate downgrades only to REVIEW, never all the way to ALLOW/STEP_UP --
    this is a deliberate asymmetry (see policy/gate.py RULE_DESCRIPTIONS).
    """
    txn = _make_txn()
    d = _make_detector(risk_level="CRITICAL", risk_score=0.9)
    c = _make_critic(verdict="CHALLENGE", adjustment="LOW", n_counter=3)
    result = decide(txn, d, c, _observed(c))
    assert result.action == "REVIEW"
    assert result.triggered_rule == "R9_CRITICAL_STRONG_CHALLENGE"
    assert result.action != "ALLOW"
    assert result.action != "STEP_UP"


def test_policy_decision_is_deterministic():
    """Same inputs must always produce the same output -- no randomness."""
    txn = _make_txn()
    d = _make_detector(risk_level="HIGH", risk_score=0.7)
    c = _make_critic(verdict="CONFIRM", adjustment="HIGH")
    results = [decide(txn, d, c) for _ in range(10)]
    actions = {r.action for r in results}
    rules = {r.triggered_rule for r in results}
    assert len(actions) == 1
    assert len(rules) == 1


# ── Baseline model tests ─────────────────────────────────────────────

def test_baseline_trains_and_predicts():
    splits = load_splits()
    model = train_baseline(splits["train"], backend="logistic_regression")
    assert model.backend == "logistic_regression"
    assert model.training_rows == len(splits["train"])

    proba = predict_risk(model, splits["test"])
    assert len(proba) == len(splits["test"])
    assert all(0.0 <= p <= 1.0 for p in proba)


def test_baseline_evaluate_returns_expected_keys():
    splits = load_splits()
    model = train_baseline(splits["train"], backend="logistic_regression")
    metrics = evaluate_model(model, splits["test"])
    for key in ["precision", "recall", "f1", "roc_auc", "confusion_matrix", "model_backend"]:
        assert key in metrics
    assert metrics["model_backend"] == "logistic_regression"


def test_data_split_is_deterministic_and_disjoint():
    splits_a = load_splits()
    splits_b = load_splits()
    assert splits_a["test"]["transaction_id"].tolist() == splits_b["test"]["transaction_id"].tolist()

    train_ids = set(splits_a["train"]["transaction_id"])
    val_ids = set(splits_a["val"]["transaction_id"])
    test_ids = set(splits_a["test"]["transaction_id"])
    assert train_ids.isdisjoint(val_ids)
    assert train_ids.isdisjoint(test_ids)
    assert val_ids.isdisjoint(test_ids)


# ── Full pipeline wiring tests ───────────────────────────────────────

def test_full_pipeline_runs_without_llm():
    splits = load_splits()
    model = train_baseline(splits["train"], backend="logistic_regression")
    txn = Transaction(**splits["test"].iloc[0].to_dict())

    result = run_pipeline(txn, model, use_llm_detector=False, use_llm_critic=False)

    assert result.transaction.transaction_id == txn.transaction_id
    assert result.detector.transaction_id == txn.transaction_id
    assert result.evidence.transaction_id == txn.transaction_id
    assert result.critic.transaction_id == txn.transaction_id
    assert result.decision.transaction_id == txn.transaction_id
    assert result.decision.action in ("ALLOW", "STEP_UP", "REVIEW", "BLOCK")


def test_full_pipeline_evidence_is_real_not_hallucinated():
    """
    Evidence values must trace back to the actual customer/transaction
    records (via app/mcp/evidence_tools.py), not be re-derived purely
    from the input Transaction object.
    """
    splits = load_splits()
    model = train_baseline(splits["train"], backend="logistic_regression")
    row = splits["test"].iloc[0]
    txn = Transaction(**row.to_dict())

    txn.account_age_days += 100
    result = run_pipeline(txn, model, use_llm_detector=False, use_llm_critic=False)
    assert result.evidence.tool_status["customer_history"] == "success"

    # account_age_days in the evidence packet should match the customer
    # record looked up via MCP, which should equal what's in the source
    # transaction row (since the dataset was generated consistently)
    assert result.evidence.account_age_days == int(row["account_age_days"])
    assert result.evidence.prior_chargebacks == int(row["prior_chargebacks"])


if __name__ == "__main__":
    import subprocess
    print("Run with: python -m pytest tests/test_risk_pipeline.py -v")


def test_ungrounded_and_duplicate_citations():
    txn = _make_txn()
    d = _make_detector()
    c = _make_critic("CHALLENGE", "LOW", 2)
    packet = _observed(c)
    packet.contradicting_fraud_signals = ["one"]
    c.counter_evidence = ["one", "one", "unobserved"]
    assert decide(txn, d, c, packet).triggered_rule == "R6_HIGH_CONFIRMED"
    assert decide(txn, _make_detector("MEDIUM", 0.42), c).triggered_rule == "R3_MEDIUM_STEP_UP"


def test_history_cutoff_and_legacy_unknown():
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    from app.mcp import evidence_tools as tools

    with TemporaryDirectory() as temp:
        directory = Path(temp)
        (directory / "transactions.csv").write_text(
            "transaction_id,customer_id,timestamp,amount_inr\n"
            "future,c,2026-01-03T00:00:00Z,500\n"
            "tie,c,2026-01-02T00:00:00Z,900\n"
            "earlier,c,2026-01-01T00:00:00Z,75\n"
            "old,d,,10\n"
        )
        with patch.object(tools, "_index", tools._load_index(directory)):
            history = tools.get_transaction_history("c", "tie", "2026-01-02T01:00:00+01:00")
            assert history["customer_avg_amount"] == 75 and history["customer_txn_count_seen"] == 1
            assert tools.get_transaction_history("d")["mcp_status"] == "undated_history"
            assert tools.get_transaction_history("d", "tie")["mcp_status"] == "timestamp_mismatch"


def test_missing_evidence_is_neutral():
    from app.agents.investigator import _classify_evidence
    signals = _classify_evidence(_make_txn(new_device=True), {})
    assert signals == ([], [])


def _http_row(index=0):
    import pandas as pd
    from app.main import ROOT
    frame = pd.read_csv(ROOT / "data/demo_transactions.csv")
    row = frame.iloc[index].to_dict()
    row.pop("is_fraud")
    return row


def test_asgi_parallel_requests_share_real_sessions(monkeypatch):
    import asyncio
    import httpx
    from app.main import app

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("AEGIS_MCP_POOL_SIZE", "2")
    monkeypatch.setenv("AEGIS_MODEL_BACKEND", "logistic_regression")

    async def exercise():
        async with app.router.lifespan_context(app):
            pool = app.state.pool
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                rows = [_http_row(i) for i in range(8)]
                responses = await asyncio.gather(*(api.post("/api/analyze", json=row) for row in rows))
                for row, response in zip(rows, responses):
                    assert response.status_code == 200, response.text
                    data = response.json()
                    assert data["decision"]["transaction_id"] == row["transaction_id"]
                    assert data["evidence"]["customer_id"] == row["customer_id"]
                    assert data["evidence"]["tool_status"]["customer_history"] == "success"
                    assert data["critic"]["execution"]["reason"] == "missing_key"
                    assert data["detector"]["model_source"] == "logistic_regression"
                batch = await api.post("/api/analyze/batch", json=rows[:2])
                assert all(item["critic"]["execution"]["mode"] == "deterministic"
                           for item in batch.json()["results"])
                assert [slot.starts for slot in pool.slots] == [1, 1]
        assert all(slot.owner is None for slot in pool.slots)

    asyncio.run(exercise())


def test_real_mcp_child_exit_mid_bundle_recovers(monkeypatch):
    import asyncio
    import httpx
    import mcp.client.stdio as stdio
    from app.main import app
    from app.mcp import client as mcp_client

    children = []
    spawn = stdio._create_platform_compatible_process
    get_customer = mcp_client.get_customer_history

    async def capture(*args, **kwargs):
        process = await spawn(*args, **kwargs)
        children.append(process)
        return process

    async def lose_first_child(*args, **kwargs):
        data = await get_customer(*args, **kwargs)
        if len(children) == 1 and children[0].returncode is None:
            children[0].kill()
            await children[0].wait()
        return data

    monkeypatch.setattr(stdio, "_create_platform_compatible_process", capture)
    monkeypatch.setattr(mcp_client, "get_customer_history", lose_first_child)
    monkeypatch.setenv("AEGIS_MODEL_BACKEND", "logistic_regression")
    monkeypatch.setenv("AEGIS_MCP_POOL_SIZE", "1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                for _ in range(2):
                    response = await api.post("/api/analyze", json=_http_row())
                    assert response.status_code == 200, response.text
                    assert response.json()["evidence"]["tool_status"]["velocity"] == "success"
                assert app.state.pool.slots[0].starts == 2
        assert len(children) == 2
        assert all(child.returncode is not None for child in children)
    asyncio.run(exercise())


def test_pool_capacity_deadline_and_cancellation(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    import pytest
    from app.mcp.client import EvidencePool, EvidenceUnavailable
    from app.agents import investigator

    @asynccontextmanager
    async def local():
        yield object()

    async def exercise():
        entered = asyncio.Event()
        async def blocked(*args, **kwargs):
            entered.set()
            await asyncio.sleep(60)

        monkeypatch.setattr(investigator, "investigate_async", blocked)
        async with EvidencePool(1, 0.2, local) as pool:
            slot = await pool.free.get()
            with pytest.raises(EvidenceUnavailable, match="busy"):
                await pool.investigate(None, None)
            pool.free.put_nowait(slot)
            task = asyncio.create_task(pool.investigate(None, None))
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert pool.free.qsize() == 1 and slot.owner is None
            with pytest.raises(EvidenceUnavailable, match="unavailable"):
                await pool.investigate(None, None)
            assert slot.starts == 3
    asyncio.run(exercise())


def test_gemini_transport_retry_schema_and_deadline(monkeypatch):
    import asyncio
    import json
    import httpx
    import pytest
    from typing import Literal
    from app.agents._llm_timeout import ProviderFailure, StructuredOutput, generate
    from app.agents.detector import explain_async

    class Reply(StructuredOutput):
        value: Literal["ok"]

    def packet(body):
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {
            "parts": [{"text": json.dumps(body)}]}}]})

    monkeypatch.setenv("GEMINI_API_KEY", "offline-test")
    monkeypatch.setenv("AEGIS_GEMINI_TIMEOUT_SECONDS", "3")
    async def exercise():
        responses = [httpx.Response(429, headers={"Retry-After": "0"}), packet({"value": "ok"}),
                     packet({"value": "ok", "extra": True}), httpx.Response(403),
                     packet({"fraud_hypothesis": "review", "signals": ["invented"]}),
                     httpx.Response(429, headers={"Retry-After": "60"})]
        def serve(request):
            assert request.headers["x-goog-api-key"] == "offline-test"
            return responses.pop(0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            parsed, attempts = await generate("probe", Reply, client=client)
            assert parsed.value == "ok" and attempts == 2
            for reason in ("invalid_output", "access_denied"):
                with pytest.raises(ProviderFailure) as error:
                    await generate("probe", Reply, client=client)
                assert error.value.reason == reason and error.value.attempts == 1
            result = await explain_async(_make_txn(), 0.4, client=client)
            assert result.execution.reason == "unsupported_signals"
            assert "invented" not in result.signals
            with pytest.raises(ProviderFailure) as error:
                await generate("probe", Reply, client=client)
            assert error.value.reason == "rate_limit" and error.value.attempts == 1
            assert not responses

        cancelled = asyncio.Event()
        async def hang(request):
            try:
                await asyncio.sleep(60)
            finally:
                cancelled.set()
        monkeypatch.setenv("AEGIS_GEMINI_TIMEOUT_SECONDS", "0.03")
        async with httpx.AsyncClient(transport=httpx.MockTransport(hang)) as client:
            with pytest.raises(ProviderFailure) as error:
                await generate("probe", Reply, client=client)
            assert error.value.reason == "deadline" and cancelled.is_set()
    asyncio.run(exercise())


def test_critic_rejects_inconsistent_challenge(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app.agents import critic
    from app.agents.critic import _Review

    async def forged(*args, **kwargs):
        return _Review(verdict="CHALLENGE", recommended_adjustment="LOW",
                       counter_evidence=["not observed"], supporting_evidence_acknowledged=[],
                       critic_reasoning="release"), 1
    monkeypatch.setattr(critic, "generate", forged)
    review = asyncio.run(critic.challenge_async(
        _make_txn(), _make_detector(), SimpleNamespace(
            supporting_fraud_signals=[], contradicting_fraud_signals=[], tool_status={})))
    assert review.execution.reason == "inconsistent_review"
    assert decide(_make_txn(), _make_detector(), review).action == "REVIEW"


def test_worker_rate_window_and_expiry(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from app import main
    window = main.RateWindow()
    clock = [1]
    monkeypatch.setattr(main.time, "monotonic", lambda: clock[0])
    for _ in range(20):
        window.check(("ip", "single"), 20)
    with pytest.raises(HTTPException) as exc:
        window.check(("ip", "single"), 20)
    assert exc.value.status_code == 429
    window.check(("ip", "batch"), 5)
    clock[0] += 61
    window.check(("ip", "single"), 20)
    assert len(window.clients) == 1


def test_normal_api_path_with_structured_provider_and_validation(monkeypatch):
    import asyncio
    import json
    import httpx
    from app.main import app

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("AEGIS_MODEL_BACKEND", "logistic_regression")

    def provider(request):
        payload = json.loads(request.content)
        prompt = payload["contents"][0]["parts"][0]["text"]
        facts = json.loads(prompt[prompt.index("{"):])
        if "signals" in facts:
            answer = {"fraud_hypothesis": facts["signals"][0], "signals": facts["signals"][:1]}
        else:
            answer = {"verdict": "CONFIRM", "recommended_adjustment": facts["tier"],
                      "counter_evidence": [], "supporting_evidence_acknowledged": facts["supporting"][:1],
                      "critic_reasoning": "Evidence supports this tier."}
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {
            "parts": [{"text": json.dumps(answer)}]}}]})

    async def exercise():
        async with app.router.lifespan_context(app):
            monkeypatch.setenv("GEMINI_API_KEY", "offline-test")
            async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as simulated:
                app.state.client = simulated
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                    row = _http_row()
                    data = (await api.post("/api/analyze", json=row)).json()
                    for stage in ("detector", "critic"):
                        assert data[stage]["execution"]["mode"] == "gemini"
                        assert data[stage]["execution"]["attempts"] == 1
                    for bad in ({"is_fraud": 1}, {"velocity_1h": row["velocity_24h"] + 1},
                                {"timestamp": "2026-01-01T00:00:00"}):
                        response = await api.post("/api/analyze", json={**row, **bad})
                        assert response.status_code == 422
    asyncio.run(exercise())


def test_unavailable_evidence_returns_no_decision(monkeypatch):
    import asyncio
    import httpx
    from app import main
    from app.agents import investigator
    from app.mcp.client import EvidenceUnavailable

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("AEGIS_MODEL_BACKEND", "logistic_regression")
    monkeypatch.setenv("AEGIS_MCP_POOL_SIZE", "1")

    async def exercise():
        async with main.app.router.lifespan_context(main.app):
            attempts = []
            async def unavailable(*args, **kwargs):
                attempts.append(1)
                raise EvidenceUnavailable("internal diagnostic")
            monkeypatch.setattr(investigator, "investigate_async", unavailable)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as api:
                response = await api.post("/api/analyze", json=_http_row())
                assert response.status_code == 503 and "decision" not in response.json()
                assert "internal diagnostic" not in response.text and len(attempts) == 2
    asyncio.run(exercise())


def test_gemini_diagnostic_missing_key(monkeypatch, capsys):
    import asyncio
    import json
    from scripts.diagnose_gemini_connectivity import main
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert asyncio.run(main()) == 2
    assert json.loads(capsys.readouterr().out) == {"ok": False, "reason": "missing_key", "attempts": 0}
