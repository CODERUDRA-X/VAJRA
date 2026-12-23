import asyncio
import hashlib
import hmac
import json
from datetime import datetime, timezone

import httpx
import pytest

from app import main
from app.integrations import razorpay_webhook as rzp
from app.services.merchant import digest, scoped_id

SECRETS = {"shop": "shop-webhook-secret", "other": "other-webhook-secret"}
CREATED = 1767225600  # 2026-01-01T00:00:00Z == 05:30 IST
URL = "/v1/webhooks/razorpay/{}"


def payment_event(event="payment.authorized", amount=80050, method="upi", **overrides):
    entity = {"id": "pay_Nx1A2b3C4d5E6f", "entity": "payment", "amount": amount, "currency": "INR",
              "status": "authorized", "method": method, "international": False, "created_at": CREATED,
              "notes": [], "contact": "+919876543210", "email": "buyer@example.com", "vpa": "buyer@okhdfc"}
    entity.update(overrides)
    return {"entity": "event", "event": event, "contains": ["payment"],
            "payload": {"payment": {"entity": entity}}, "created_at": CREATED}


def raw(event):
    return json.dumps(event, separators=(",", ":")).encode()


def sign(secret, body):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def hdr(secret, body, event_id="evt_001"):
    return {"X-Razorpay-Signature": sign(secret, body), "X-Razorpay-Event-Id": event_id,
            "Content-Type": "application/json"}


@pytest.fixture
def calls(monkeypatch, tmp_path):
    monkeypatch.setenv("AEGIS_MERCHANT_KEYS", json.dumps({"shop": digest("k1"), "other": digest("k2")}))
    monkeypatch.setenv("AEGIS_RAZORPAY_WEBHOOK_SECRETS", json.dumps(SECRETS))
    monkeypatch.setenv("AEGIS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("AEGIS_MODEL_BACKEND", "logistic_regression")
    for name in ("GEMINI_API_KEY", "AEGIS_RAZORPAY_SHADOW_MODE", "AEGIS_EVIDENCE_DIR"):
        monkeypatch.delenv(name, raising=False)
    seen = []
    original = main.run_pipeline_async

    async def measured(txn, *args, **kwargs):
        seen.append(txn)
        return await original(txn, *args, **kwargs)
    monkeypatch.setattr(main, "run_pipeline_async", measured)
    return seen


def serve(scenario):
    async def go():
        async with main.lifespan(main.app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as api:
                await scenario(api)
    asyncio.run(go())


# ---------- pure unit tests ----------

def test_signature_is_checked_over_raw_bytes_in_constant_time():
    body = b'{"a": 1}'
    good = sign("secret-value-1", body)
    assert rzp.verify_signature("secret-value-1", body, good)
    assert rzp.verify_signature("secret-value-1", body, good.upper())  # hex case does not matter
    assert not rzp.verify_signature("secret-value-1", body + b" ", good)  # one extra byte breaks it
    assert not rzp.verify_signature("secret-value-2", body, good)
    assert not rzp.verify_signature("secret-value-1", body, None)
    assert not rzp.verify_signature("secret-value-1", body, "")
    assert not rzp.verify_signature("secret-value-1", body, "\u00e9" * 64)  # non-ASCII must not raise


@pytest.mark.parametrize("paise,inr", [(80050, 800.5), (1, 0.01), (10, 0.1), (99999999, 999999.99), (100, 1.0)])
def test_paise_to_inr_is_exact(paise, inr):
    assert rzp.paise_to_inr(paise) == inr


@pytest.mark.parametrize("bad", [0, -5, 800.5, "100", True, None, 10**13])
def test_paise_rejects_non_integer_or_non_positive(bad):
    with pytest.raises(rzp.Malformed):
        rzp.paise_to_inr(bad)


def test_mapping_forwards_event_time_and_hides_pii():
    txn, defaulted = rzp.map_event(payment_event())
    assert txn.timestamp == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert txn.hour_of_day == 5 and txn.amount_inr == 800.5 and txn.payment_method == "upi"
    assert txn.transaction_id == "pay_Nx1A2b3C4d5E6f" and txn.is_fraud is None
    assert txn.customer_id.startswith("rzp-cust-")
    assert "9876543210" not in txn.model_dump_json() and "example.com" not in txn.model_dump_json()
    assert "velocity_1h" in defaulted and "new_device" in defaulted


def test_mapping_reads_signed_notes_and_native_customer_id():
    notes = {"vajra_velocity_1h": "3", "vajra_velocity_24h": 5, "vajra_new_device": "true",
             "vajra_account_age_days": "400"}
    txn, defaulted = rzp.map_event(payment_event(notes=notes, customer_id="cust_ABC123", method="emi"))
    assert (txn.velocity_1h, txn.velocity_24h, txn.new_device, txn.account_age_days) == (3, 5, True, 400)
    assert txn.customer_id == "cust_ABC123" and txn.payment_method == "card"
    assert not {"velocity_1h", "velocity_24h", "new_device", "account_age_days"} & set(defaulted)


@pytest.mark.parametrize("event", [
    payment_event(event="payment.failed"), payment_event(currency="USD"), payment_event(method="paylater"),
])
def test_unsupported_events_are_ignored_not_errors(event):
    with pytest.raises(rzp.Ignored):
        rzp.map_event(event)


@pytest.mark.parametrize("event", [
    payment_event(amount=800.5), payment_event(created_at="yesterday"), payment_event(created_at=True),
    payment_event(notes={"vajra_velocity_1h": "-1"}), payment_event(notes={"vajra_new_device": "maybe"}),
    payment_event(notes={"vajra_velocity_1h": 9, "vajra_velocity_24h": 2}),  # hourly > daily
    {"event": "payment.authorized", "payload": {}},
])
def test_malformed_payloads_are_rejected(event):
    with pytest.raises(rzp.Malformed):
        rzp.map_event(event)


def test_secrets_config_validation():
    keys = {"shop": "x"}
    assert rzp.parse_webhook_secrets(json.dumps({"shop": "long-enough-secret"}), keys)
    for bad in ('["list"]', json.dumps({"shop": "short"}), json.dumps({"ghost": "long-enough-secret"})):
        with pytest.raises(ValueError):
            rzp.parse_webhook_secrets(bad, keys)


# ---------- end-to-end: the four demo checks ----------

def test_four_checks_replay_409_401_and_time_forwarding(calls):
    event = payment_event()
    body = raw(event)

    async def scenario(api):
        url = URL.format("shop")
        # 1. valid signed webhook -> shadow verdict
        first = await api.post(url, content=body, headers=hdr(SECRETS["shop"], body))
        assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"
        result = first.json()
        assert result["execution_mode"] == "shadow" and result["enforcement_action"] is None
        assert result["transaction"]["amount_inr"] == 800.5
        assert datetime.fromisoformat(result["as_of"].replace("Z", "+00:00")) == datetime(2026, 1, 1, tzinfo=timezone.utc)
        assert "velocity_1h" in first.headers["X-Vajra-Defaulted-Fields"].split(",")
        assert "9876543210" not in first.text and "example.com" not in first.text
        assert len(calls) == 1 and calls[0].timestamp == datetime(2026, 1, 1, tzinfo=timezone.utc)
        assert calls[0].amount_inr == 800.5 and calls[0].hour_of_day == 5
        assert calls[0].customer_id == scoped_id("shop", result["transaction"]["customer_id"])
        # 2. duplicate retry (same event id, same bytes) -> byte-identical replay, no second pipeline run
        retry = await api.post(url, content=body, headers=hdr(SECRETS["shop"], body))
        assert retry.status_code == 200 and retry.headers["Idempotency-Replayed"] == "true"
        assert retry.content == first.content and len(calls) == 1
        # 3. tampered amount, correctly re-signed, SAME event id -> 409
        tampered = raw(payment_event(amount=9000050))
        conflict = await api.post(url, content=tampered, headers=hdr(SECRETS["shop"], tampered))
        assert conflict.status_code == 409 and len(calls) == 1
        # 4. bad / missing signature, or tampered bytes under the original signature -> 401
        wrong = await api.post(url, content=body, headers=hdr("not-the-secret!!", body, "evt_002"))
        missing = await api.post(url, content=body, headers={"X-Razorpay-Event-Id": "evt_003"})
        swapped = await api.post(url, content=tampered, headers=hdr(SECRETS["shop"], body, "evt_004"))
        assert (wrong.status_code, missing.status_code, swapped.status_code) == (401, 401, 401)
        assert len(calls) == 1
    serve(scenario)


def test_eight_concurrent_deliveries_run_one_pipeline(calls):
    body = raw(payment_event())

    async def scenario(api):
        responses = await asyncio.gather(*(api.post(URL.format("shop"), content=body,
                                                    headers=hdr(SECRETS["shop"], body, "evt_race")) for _ in range(8)))
        assert all(r.status_code == 200 for r in responses)
        assert all(r.content == responses[0].content for r in responses)
        assert sum(r.headers["Idempotency-Replayed"] == "false" for r in responses) == 1
        assert len(calls) == 1
    serve(scenario)


def test_tenant_isolation_and_unknown_merchant(calls):
    body = raw(payment_event())

    async def scenario(api):
        mine = await api.post(URL.format("shop"), content=body, headers=hdr(SECRETS["shop"], body, "evt_same"))
        theirs = await api.post(URL.format("other"), content=body, headers=hdr(SECRETS["other"], body, "evt_same"))
        assert mine.status_code == theirs.status_code == 200
        assert theirs.headers["Idempotency-Replayed"] == "false"  # same event id, other tenant: independent
        assert len(calls) == 2 and calls[0].customer_id != calls[1].customer_id
        # a merchant's secret never authenticates another merchant's endpoint, and unknown merchants look identical
        cross = await api.post(URL.format("other"), content=body, headers=hdr(SECRETS["shop"], body, "evt_x"))
        ghost = await api.post(URL.format("ghost"), content=body, headers=hdr(SECRETS["shop"], body, "evt_x"))
        assert cross.status_code == ghost.status_code == 401 and cross.json() == ghost.json()
        assert len(calls) == 2
    serve(scenario)


def test_signature_covers_raw_bytes_not_parsed_json(calls):
    event = payment_event()
    compact, pretty = raw(event), json.dumps(event, indent=2).encode()  # same JSON, different bytes

    async def scenario(api):
        url = URL.format("shop")
        reformatted = await api.post(url, content=pretty, headers=hdr(SECRETS["shop"], compact, "evt_fmt"))
        assert reformatted.status_code == 401
        honest = await api.post(url, content=pretty, headers=hdr(SECRETS["shop"], pretty, "evt_fmt"))
        assert honest.status_code == 200 and len(calls) == 1
    serve(scenario)


def test_ignored_malformed_missing_event_id_and_oversize(calls):
    async def scenario(api):
        url = URL.format("shop")
        failed = raw(payment_event(event="payment.failed"))
        ignored = await api.post(url, content=failed, headers=hdr(SECRETS["shop"], failed, "evt_f"))
        assert ignored.status_code == 200 and ignored.json()["status"] == "ignored"
        bad = raw(payment_event(amount=800.5))
        assert (await api.post(url, content=bad, headers=hdr(SECRETS["shop"], bad, "evt_b"))).status_code == 422
        ok = raw(payment_event())
        no_id = {"X-Razorpay-Signature": sign(SECRETS["shop"], ok)}
        assert (await api.post(url, content=ok, headers=no_id)).status_code == 400
        weird = hdr(SECRETS["shop"], ok, "bad id with spaces")
        assert (await api.post(url, content=ok, headers=weird)).status_code == 400
        huge = b"x" * (rzp.MAX_BODY_BYTES + 1)
        assert (await api.post(url, content=huge, headers=hdr(SECRETS["shop"], huge))).status_code == 413
        assert calls == []
    serve(scenario)


def test_enforcement_requires_explicit_override(calls, monkeypatch):
    monkeypatch.setenv("AEGIS_RAZORPAY_SHADOW_MODE", "false")
    body = raw(payment_event())

    async def scenario(api):
        result = (await api.post(URL.format("shop"), content=body, headers=hdr(SECRETS["shop"], body))).json()
        assert result["execution_mode"] == "enforce"
        assert result["enforcement_action"] == result["decision"]["action"]
    serve(scenario)


@pytest.mark.parametrize("name,value", [
    ("AEGIS_RAZORPAY_WEBHOOK_SECRETS", json.dumps({"ghost": "long-enough-secret"})),
    ("AEGIS_RAZORPAY_SHADOW_MODE", "maybe"),
])
def test_startup_rejects_bad_configuration(calls, monkeypatch, name, value):
    monkeypatch.setenv(name, value)

    async def start():
        async with main.lifespan(main.app):
            pass
    with pytest.raises(ValueError):
        asyncio.run(start())
