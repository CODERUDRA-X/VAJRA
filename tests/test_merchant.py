import asyncio
import json

import httpx
import pandas as pd
import pytest
from fastapi import HTTPException

from app import main
from app.models.baseline import probability_pair, train_baseline
from app.services.data_split import load_splits
from app.services.merchant import MerchantStore, digest, scoped_id


def test_calibration_on_disjoint_validation():
    splits = load_splits()
    with pytest.raises(ValueError, match="overlaps"):
        train_baseline(splits["train"], "logistic_regression", validation=splits["train"])
    model = train_baseline(splits["train"], "logistic_regression", validation=splits["val"])
    raw, fitted = probability_pair(model, splits["test"])
    y = splits["test"].is_fraud
    assert model.calibration_rows == 135
    assert ((fitted-y)**2).mean() < ((raw-y)**2).mean()


def test_merchant_api_contract_and_durable_replay(monkeypatch, tmp_path):
    config = json.dumps({"shop": digest("first"), "other": digest("second")})
    monkeypatch.setenv("AEGIS_MERCHANT_KEYS", config)
    monkeypatch.setenv("AEGIS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("AEGIS_MODEL_BACKEND", "logistic_regression")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    original = main.run_pipeline_async
    calls = []
    async def measured(txn, *args, **kwargs):
        calls.append(txn)
        return await original(txn, *args, **kwargs)
    monkeypatch.setattr(main, "run_pipeline_async", measured)
    txn = pd.read_csv(main.ROOT / "data/demo_transactions.csv").iloc[0].to_dict()
    txn.pop("is_fraud")
    txn["timestamp"] = "2025-01-01T00:00:00Z"
    ledger = tmp_path / "evidence"
    ledger.mkdir()
    event = {**txn, **{field: scoped_id("other", txn[field]) for field in ("customer_id", "transaction_id")}}
    pd.DataFrame([event]).to_csv(ledger / "transactions.csv", index=False)
    monkeypatch.setenv("AEGIS_EVIDENCE_DIR", str(ledger))
    payload = {"transaction": txn}
    headers = {"X-API-Key": "first", "Idempotency-Key": "retry.1"}
    url = "/v1/evaluate-transaction"

    async def scenario():
        async with main.lifespan(main.app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as api:
                for h in ({}, {**headers, "X-API-Key": "invalid"}):
                    assert (await api.post(url, json=payload, headers=h)).status_code == 401
                assert (await api.post(url, json=payload, headers={"X-API-Key":"first"})).status_code == 422
                assert (await api.post("/api/analyze", json=txn)).status_code == 403
                responses = await asyncio.gather(*(api.post(url, headers=headers, json=payload) for _ in range(8)))
                assert all(r.status_code == 200 for r in responses)
                body = responses[0].content
                assert all(r.content == body for r in responses)
                assert sum(r.headers["Idempotency-Replayed"] == "false" for r in responses) == 1
                assert len(calls) == 1
                result = responses[0].json()
                assert result["enforcement_action"] is None and result["execution_mode"] == "shadow"
                assert result["transaction"]["customer_id"] == txn["customer_id"]
                assert result["point_in_time_status"] == "partial"
                assert result["evidence"]["tool_status"]["customer_history"] == "not_found"
                assert calls[0].customer_id == scoped_id("shop", txn["customer_id"])
                assert (await api.post(url, headers=headers, json={**payload, "shadow_mode":False})).status_code == 409
                changed = await api.post(url, headers={**headers,"X-API-Key":"second"}, json={**payload,"shadow_mode":False})
                assert changed.json()["enforcement_action"] == changed.json()["decision"]["action"]
                assert changed.json()["execution_mode"] == "enforce" and len(calls) == 2
                assert changed.json()["point_in_time_status"] == "verified"
                assert calls[1].customer_id != calls[0].customer_id
                main.app.state.merchants = MerchantStore(config, tmp_path)
                assert (await api.post(url, headers=headers, json=payload)).content == body
                assert len(calls) == 2
                assert (await api.get("/api/portfolio")).status_code == 200
    asyncio.run(scenario())


def test_failed_evaluation_can_retry(tmp_path):
    store = MerchantStore(json.dumps({"a":digest("k")}),tmp_path)
    from pydantic import BaseModel
    class Result(BaseModel):
        value: int
    async def fail():
        raise HTTPException(503, "Unavailable")
    async def success():
        return Result(value=4)
    async def scenario():
        with pytest.raises(HTTPException):
            await store.evaluate("a","key",{},fail)
        assert await store.evaluate("a","key",{},success) == (b'{"value":4}', False)
        assert await store.evaluate("a","key",{},fail) == (b'{"value":4}', True)
    asyncio.run(scenario())


def _worker(state_path, counter_path, start, queue):
    from app.schemas.risk import AgentExecution
    store = MerchantStore(json.dumps({"a": digest("k")}), state_path)
    async def compute():
        with open(counter_path, "a") as counter:
            counter.write("computed\n")
        await asyncio.sleep(0.08)
        return AgentExecution(mode="deterministic", attempts=0)
    start.wait(10)
    queue.put(asyncio.run(store.evaluate("a", "same", {"amount": 30}, compute)))


def test_independent_processes_share_retry_ledger(tmp_path):
    import multiprocessing
    ctx = multiprocessing.get_context("spawn")
    start, queue = ctx.Event(), ctx.Queue()
    counter = tmp_path / "calls"
    MerchantStore(json.dumps({"a": digest("k")}), tmp_path)
    workers = [ctx.Process(target=_worker, args=(tmp_path, counter, start, queue)) for _ in range(2)]
    for worker in workers:
        worker.start()
    start.set()
    try:
        first, second = (queue.get(timeout=25) for _ in workers)
        assert first[0] == second[0] and first[1] != second[1]
        assert counter.read_text().splitlines() == ["computed"]
    finally:
        for worker in workers:
            worker.join(timeout=5)
            if worker.is_alive():
                worker.terminate()
                worker.join()
        queue.close()
