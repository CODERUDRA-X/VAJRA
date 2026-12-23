#!/usr/bin/env python3
"""VAJRA red-team simulator: four adversarial scenarios, end to end, fully offline.

Every scenario enters through the signed Razorpay webhook (Stage 1), runs the real model, the real MCP stdio
evidence tools reading a point-in-time ledger, the real critic validation code and the deterministic policy gate.

  A  Penny-drop probe -> Rs 49,000 drain       expect REVIEW or BLOCK
  B  Midnight VIP account takeover              expect STEP_UP via R4 (not a blind BLOCK)
  C  Legitimate repeat buyer (+ seeded cohort)  expect ALLOW, zero false blocks
  D  8-thread webhook replay race + 1 tamper    expect 8 byte-identical 200s and one 409
  (+ an unscored INFO probe: the quiet takeover with no velocity burst, a known blind spot)

Isolation: all state (ledger, retry store) lives in a temporary directory; repo CSVs are only read by the
model trainer, never written. Network: none. The server binds 127.0.0.1 only.

HONEST LIMITS (also printed in the scorecard footer)
  * The critic is an OFFLINE DETERMINISTIC STAND-IN (the repo's rule-based dev-critic rule, served in Gemini's
    wire format so critic.py's grounding checks still run). It is NOT an LLM. B's STEP_UP demonstrates the gate
    plus verified-evidence plumbing, not LLM judgment.
  * The model is trained on the repo's synthetic data. Request context equals the verified ledger snapshot.
  * A and C verdicts come from the model score and the evidence. B's profile was chosen so the detector tier is
    HIGH (the only tier from which R4 is reachable); the unscored INFO probe shows what happens without it.

Usage:
  python scripts/redteam_attacker.py
  python scripts/redteam_attacker.py --transport asgi --out artifacts/redteam_scorecard.json
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import csv
import hashlib
import hmac
import json
import os
import random
import socket
import sqlite3
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from app.integrations import razorpay_webhook as rzp  # noqa: E402
from app.services.merchant import scoped_id  # noqa: E402

MERCHANT = "pilot"
API_KEY = "redteam-api-key-not-a-secret"
WEBHOOK_SECRET = "redteam-webhook-secret-not-a-secret"
UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30))
LEVELS = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
MCP_SHORT = {"customer_history": "cust", "device_history": "dev", "velocity": "vel",
             "transaction_history": "hist", "chargeback_history": "cb"}
CRITIC_LABEL = "OFFLINE DETERMINISTIC STAND-IN (repo rule-based dev critic over Gemini wire format; not an LLM)"
LEDGER_COLUMNS = ("transaction_id", "timestamp", "customer_id", "amount_inr", "payment_method", "hour_of_day",
                  "velocity_1h", "velocity_24h", "new_device", "geo_mismatch", "billing_shipping_mismatch",
                  "failed_attempts_prior", "account_age_days", "prior_successful_txns", "prior_chargebacks",
                  "known_device_count")


# --------------------------------------------------------------------------------------------------
# Point-in-time ledger: snapshot fields are DERIVED from the events, never typed in by hand.
# --------------------------------------------------------------------------------------------------
class Ledger:
    """Event-time ledger for the MCP evidence tools.

    Snapshot definitions (event time T, earlier events only, windows are open at the far end):
      velocity_1h / velocity_24h   attempts (any outcome) in (T-1h, T) / (T-24h, T)
      failed_attempts_prior        failed attempts in (T-1h, T)
      prior_successful_txns        successful events before T
      known_device_count           distinct devices seen before T; new_device = this device is not among them
      account_age_days             whole days between account creation and T
    """

    def __init__(self, merchant=MERCHANT):
        self.merchant = merchant
        self.rows = []
        self._events = {}
        self._accounts = {}
        self._keys = set()

    def open_account(self, customer, created_at, prior_chargebacks=0):
        self._accounts[customer] = (created_at.astimezone(UTC), prior_chargebacks)

    def add(self, customer, key, ts, amount, method, device, *, geo_mismatch=False, billing_mismatch=False, ok=True):
        if ts.tzinfo is None:
            raise ValueError("Ledger events need timezone-aware timestamps")
        ts = ts.astimezone(UTC)
        if key in self._keys:
            raise ValueError(f"Duplicate ledger key: {key}")
        history = self._events.setdefault(customer, [])
        if history and ts <= history[-1][0]:
            raise ValueError("Ledger events must be added in strictly increasing time order per customer")
        created, chargebacks = self._accounts[customer]
        if ts < created:
            raise ValueError("Event before account creation")
        hour, day = timedelta(hours=1), timedelta(hours=24)
        devices = {d for _, _, d in history}
        snapshot = dict(
            velocity_1h=sum(1 for t, _, _ in history if t > ts - hour),
            velocity_24h=sum(1 for t, _, _ in history if t > ts - day),
            failed_attempts_prior=sum(1 for t, good, _ in history if not good and t > ts - hour),
            account_age_days=(ts - created).days,
            prior_successful_txns=sum(1 for _, good, _ in history if good),
            prior_chargebacks=chargebacks,
            known_device_count=len(devices),
            new_device=device not in devices,
            geo_mismatch=geo_mismatch,
            billing_shipping_mismatch=billing_mismatch,
        )
        history.append((ts, ok, device))
        self._keys.add(key)
        self.rows.append({"transaction_id": scoped_id(self.merchant, key),
                          "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "customer_id": scoped_id(self.merchant, customer),
                          "amount_inr": f"{amount:.2f}", "payment_method": method,
                          "hour_of_day": ts.astimezone(IST).hour, **snapshot})
        return snapshot

    def write(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=LEDGER_COLUMNS)
            writer.writeheader()
            writer.writerows(self.rows)
        return len(self.rows)


@dataclass
class Target:
    sid: str
    customer: str
    payment_id: str
    event_id: str
    ts: datetime
    amount: float
    method: str
    snapshot: dict


def _target(ledger, sid, customer, payment_id, ts, amount, method, device, **flags):
    snapshot = ledger.add(customer, payment_id, ts, amount, method, device, **flags)
    return Target(sid, customer, payment_id, "evt_rt_" + payment_id[len("pay_rt_"):], ts, amount, method, snapshot)


# --------------------------------------------------------------------------------------------------
# Scenario data
# --------------------------------------------------------------------------------------------------
VIP_HISTORY = [18500, 22400, 19800, 24100, 20500, 23300, 17900, 21800, 25000, 19200, 22900, 20100, 23800,
               18700, 21500, 24400, 20900, 22200]
VIP_SPREE = [(22, 4200, True), (19, 6800, True), (16, 3500, True), (13, 7200, True), (9, 5100, True), (5, 8900, True)]
REPEAT_BUYER_HISTORY = [1850, 2100, 1760, 2240, 1980, 2050, 1900, 2310, 1790, 2160, 1880, 2020, 2200, 1830, 2090,
                        1950, 2270, 1870, 2140, 2030]


def build_attack_a(ledger):
    customer, now = "cust_rt_A_dropper", datetime(2026, 12, 1, 10, 30, tzinfo=UTC)
    ledger.open_account(customer, now - timedelta(days=2, hours=3))
    outcomes = (True, False, True, False, True, False)
    for i, (seconds, ok) in enumerate(zip((300, 240, 180, 120, 60, 9), outcomes), 1):
        ledger.add(customer, f"pay_rt_A_probe_{i}", now - timedelta(seconds=seconds), 1.0, "card",
                   "dev-probe-bot", geo_mismatch=True, ok=ok)
    return _target(ledger, "A", customer, "pay_rt_A_target", now, 49000.0, "card", "dev-fresh-attacker",
                   geo_mismatch=True)


def _vip_history(ledger, customer, now):
    ledger.open_account(customer, now - timedelta(days=600, hours=5))
    devices = ("vip-phone", "vip-laptop", "vip-tablet")
    for i, amount in enumerate(VIP_HISTORY):
        ledger.add(customer, f"pay_rt_{customer[8:]}_hist_{i:02d}", now - timedelta(days=540 - 27 * i),
                   float(amount), "card", devices[i % 3])


def build_attack_b(ledger):
    """VIP with a 600-day clean history; a spree on the known phone all day, then a midnight checkout on a new
    device from a new geography shipping to a new address (00:20 IST)."""
    customer, now = "cust_rt_B_vip", datetime(2026, 12, 2, 18, 50, tzinfo=UTC)
    _vip_history(ledger, customer, now)
    for i, (hours, amount, ok) in enumerate(VIP_SPREE):
        ledger.add(customer, f"pay_rt_B_vip_spree_{i}", now - timedelta(hours=hours), float(amount), "card",
                   "vip-phone", ok=ok)
    ledger.add(customer, "pay_rt_B_vip_spree_6", now - timedelta(minutes=35), 6400.0, "card", "vip-phone")
    ledger.add(customer, "pay_rt_B_vip_spree_7", now - timedelta(minutes=12), 4800.0, "card", "vip-phone", ok=False)
    return _target(ledger, "B", customer, "pay_rt_B_vip_target", now, 38000.0, "card", "vip-new-tablet-2",
                   geo_mismatch=True, billing_mismatch=True)


def build_blindspot(ledger):
    """INFO probe: same VIP profile and same new device / new geography, but no velocity burst."""
    customer, now = "cust_rt_B2_quiet_vip", datetime(2026, 12, 2, 18, 50, tzinfo=UTC)
    _vip_history(ledger, customer, now)
    return _target(ledger, "B2", customer, "pay_rt_B2_target", now, 38000.0, "card", "vip-new-tablet-2",
                   geo_mismatch=True)


def build_baseline_c(ledger):
    customer, now = "cust_rt_C_repeat", datetime(2026, 12, 3, 9, 0, tzinfo=UTC)  # 14:30 IST
    ledger.open_account(customer, now - timedelta(days=300, hours=2))
    for i, amount in enumerate(REPEAT_BUYER_HISTORY):
        ledger.add(customer, f"pay_rt_C_hist_{i:02d}", now - timedelta(days=280 - 14 * i), float(amount), "upi",
                   ("c-phone", "c-laptop")[i % 2])
    ledger.add(customer, "pay_rt_C_today", now - timedelta(hours=5), 1950.0, "upi", "c-phone")
    return _target(ledger, "C", customer, "pay_rt_C_target", now, 1800.0, "upi", "c-phone")


def build_cohort(ledger, size, seed):
    """Seeded cohort of legitimate repeat buyers: known device, no mismatches, spend near their own average."""
    rng, targets = random.Random(seed), []
    base = datetime(2026, 12, 3, 6, 0, tzinfo=UTC)
    for k in range(size):
        customer, now = f"cust_rt_C_cohort_{k:02d}", base + timedelta(minutes=17 * k)
        tenure, n_hist, average, n_dev = rng.randint(90, 700), rng.randint(8, 20), rng.uniform(800, 6000), rng.randint(1, 4)
        devices = [f"{customer}-dev{j}" for j in range(n_dev)]
        ledger.open_account(customer, now - timedelta(days=tenure, hours=rng.randint(1, 20)))
        for i, hours in enumerate(sorted(rng.sample(range(2 * 24, (tenure - 5) * 24), n_hist), reverse=True)):
            ledger.add(customer, f"pay_rt_Cc{k:02d}_hist_{i:02d}", now - timedelta(hours=hours),
                       round(max(50.0, rng.gauss(average, average * 0.15)), 2),
                       rng.choice(("upi", "card", "netbanking", "wallet")), devices[i % n_dev])
        if rng.random() < 0.4:
            ledger.add(customer, f"pay_rt_Cc{k:02d}_today", now - timedelta(hours=rng.randint(2, 10)),
                       round(average, 2), "upi", devices[0])
        targets.append(_target(ledger, f"C#{k:02d}", customer, f"pay_rt_Cc{k:02d}_target", now,
                               round(average * rng.uniform(0.6, 1.3), 2), rng.choice(("upi", "card")),
                               devices[rng.randrange(n_dev)]))
    return targets


def build_attack_d(ledger):
    customer, now = "cust_rt_D_buyer", datetime(2026, 12, 4, 7, 15, tzinfo=UTC)
    ledger.open_account(customer, now - timedelta(days=200, hours=1))
    for i in range(10):
        ledger.add(customer, f"pay_rt_D_hist_{i:02d}", now - timedelta(days=190 - 17 * i),
                   2400.0 + 35 * i, "upi", ("d-phone", "d-laptop")[i % 2])
    return _target(ledger, "D", customer, "pay_rt_D_target", now, 2499.0, "upi", "d-phone")


def build_all(cohort_size=24, seed=2026):
    ledger = Ledger()
    targets = {"A": build_attack_a(ledger), "B": build_attack_b(ledger), "B2": build_blindspot(ledger),
               "C": build_baseline_c(ledger), "D": build_attack_d(ledger)}
    return ledger, targets, build_cohort(ledger, cohort_size, seed)


# --------------------------------------------------------------------------------------------------
# Razorpay webhook builder (the merchant backend: context == verified ledger snapshot)
# --------------------------------------------------------------------------------------------------
def razorpay_event(target, amount_inr=None):
    amount = target.amount if amount_inr is None else amount_inr
    notes = {}
    for field_name in rzp.INT_CONTEXT + rzp.BOOL_CONTEXT:
        value = target.snapshot[field_name]
        notes[f"vajra_{field_name}"] = ("true" if value else "false") if isinstance(value, bool) else str(value)
    entity = {"id": target.payment_id, "entity": "payment", "amount": int(Decimal(str(amount)) * 100),
              "currency": "INR", "status": "authorized", "international": False, "method": target.method,
              "captured": False, "description": "VAJRA red-team", "customer_id": target.customer,
              "notes": notes, "created_at": int(target.ts.timestamp())}
    event = {"entity": "event", "event": "payment.authorized", "contains": ["payment"],
             "payload": {"payment": {"entity": entity}}, "created_at": entity["created_at"]}
    return json.dumps(event, separators=(",", ":")).encode()


def sign(secret, body):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------------------------------
# Offline critic stand-in served in Gemini's wire format (so critic.py's grounding validation runs)
# --------------------------------------------------------------------------------------------------
def critic_rule(tier, supporting, contradicting):
    """Same rule as app.services.risk_engine._rule_based_critic_fallback, except that an unchanged tier is
    CONFIRM (critic.py rejects a CHALLENGE that does not change the tier)."""
    n_support, n_contra = len(supporting), len(contradicting)
    if n_support + n_contra <= 2 and abs(n_support - n_contra) <= 1:
        return "INSUFFICIENT_EVIDENCE", tier
    index = LEVELS.index(tier)
    if n_contra > n_support:
        adjusted = LEVELS[max(0, index - 1)]
    elif n_support > n_contra + 1:
        adjusted = LEVELS[min(3, index + 1)]
    else:
        return "CONFIRM", tier
    return ("CHALLENGE", adjusted) if adjusted != tier else ("CONFIRM", tier)


class OfflineLLMStub:
    def __init__(self):
        self.calls = {"detector": 0, "critic": 0}
        self._lock = threading.Lock()

    def __call__(self, request):
        prompt = json.loads(request.content)["contents"][0]["parts"][0]["text"]
        data = json.loads(prompt[prompt.index("{"):])
        if prompt.startswith("Explain this model score"):
            kind, out = "detector", {
                "fraud_hypothesis": (f"Offline stand-in: model score {data['score']:.3f} ({data['tier']}). "
                                     + "; ".join(data["signals"]))[:780],
                "signals": data["signals"]}
        elif prompt.startswith("Independently assess"):
            supporting, contradicting = data["supporting"], data["contradicting"]
            verdict, adjusted = critic_rule(data["tier"], supporting, contradicting)
            kind, out = "critic", {
                "verdict": verdict, "recommended_adjustment": adjusted,
                "counter_evidence": contradicting if verdict == "CHALLENGE" else [],
                "supporting_evidence_acknowledged": supporting,
                "critic_reasoning": (f"Offline stand-in: {len(supporting)} supporting vs "
                                     f"{len(contradicting)} contradicting signals.")}
        else:
            return httpx.Response(400, json={"error": "unrecognised prompt"})
        with self._lock:
            self.calls[kind] += 1
        body = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(out)}]}}]}
        return httpx.Response(200, json=body)


# --------------------------------------------------------------------------------------------------
# Servers: one sync post() interface; the app lives on its own event-loop thread in both transports.
# --------------------------------------------------------------------------------------------------
@dataclass
class Reply:
    status: int
    headers: dict
    body: bytes
    ms: float

    def json(self):
        return json.loads(self.body)


class HttpServer:
    """Real sockets: uvicorn on 127.0.0.1 in a background thread; each request is a real HTTP round trip."""
    transport = "http"

    def __init__(self, app, startup_timeout=120):
        import uvicorn
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._server = uvicorn.Server(uvicorn.Config(app, log_level="warning", loop="asyncio", lifespan="on",
                                                     access_log=False))
        self.error = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="redteam-uvicorn")
        self._thread.start()
        deadline = time.monotonic() + startup_timeout
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                self.close()
                raise RuntimeError(f"uvicorn failed to start: {self.error!r}")
            time.sleep(0.05)

    def _run(self):
        try:
            self._server.run(sockets=[self._sock])
        except BaseException as exc:  # reported to the caller through RuntimeError
            self.error = exc

    def post(self, path, body, headers, timeout=60.0):
        start = time.perf_counter()
        with httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=timeout) as client:
            response = client.post(path, content=body, headers=headers)
        return Reply(response.status_code, {k.lower(): v for k, v in response.headers.items()}, response.content,
                     (time.perf_counter() - start) * 1000)

    def close(self):
        self._server.should_exit = True
        self._thread.join(30)
        self._sock.close()


class AsgiServer:
    """In-process ASGI app on its own loop thread; callers (threads) submit requests to that loop."""
    transport = "asgi"

    def __init__(self, app, startup_timeout=120):
        from app import main
        self._main, self._app = main, app
        self.loop, self._client, self._stop, self.error = None, None, None, None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._host()), daemon=True,
                                        name="redteam-asgi")
        self._thread.start()
        if not self._ready.wait(startup_timeout) or self.error is not None:
            self.close()
            raise RuntimeError(f"ASGI app failed to start: {self.error!r}")

    async def _host(self):
        self.loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        try:
            async with self._main.lifespan(self._app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self._app),
                                             base_url="http://redteam") as client:
                    self._client = client
                    self._ready.set()
                    await self._stop.wait()
        except BaseException as exc:
            self.error = exc
        finally:
            self._ready.set()

    def post(self, path, body, headers, timeout=60.0):
        async def call():
            start = time.perf_counter()
            response = await self._client.post(path, content=body, headers=headers, timeout=timeout)
            return Reply(response.status_code, {k.lower(): v for k, v in response.headers.items()},
                         response.content, (time.perf_counter() - start) * 1000)
        return asyncio.run_coroutine_threadsafe(call(), self.loop).result(timeout + 5)

    def close(self):
        if self.loop is not None and self._stop is not None:
            self.loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(30)


@contextlib.contextmanager
def quiet_stderr_fd():
    """Hold back OS-level stderr (the MCP stdio child logs one line per tool call) and show it only on failure."""
    captured = tempfile.TemporaryFile(mode="w+b")
    saved = os.dup(2)
    sys.stderr.flush()
    os.dup2(captured.fileno(), 2)
    outcome = {"failed": False}
    try:
        yield outcome
    except BaseException:
        outcome["failed"] = True
        raise
    finally:
        sys.stderr.flush()
        os.dup2(saved, 2)
        os.close(saved)
        if outcome["failed"]:
            captured.seek(0)
            sys.stderr.write(captured.read().decode("utf-8", "replace"))
        captured.close()


@contextlib.contextmanager
def scoped_env(values):
    saved = {k: os.environ.get(k) for k in values}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


# --------------------------------------------------------------------------------------------------
# Scenario execution
# --------------------------------------------------------------------------------------------------
@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class ScenarioResult:
    sid: str
    title: str
    expected: str
    actual: str = ""
    rule: str = ""
    mcp_tools: str = ""
    latency_ms: float | None = None
    scored: bool = True
    checks: list = field(default_factory=list)
    deterministic: dict = field(default_factory=dict)
    timing: dict = field(default_factory=dict)

    @property
    def passed(self):
        return bool(self.checks) and all(c.ok for c in self.checks)

    def check(self, name, ok, detail=""):
        self.checks.append(Check(name, bool(ok), str(detail)))
        return bool(ok)


class Context:
    def __init__(self, server, calls, stub, db_path):
        self.server, self.calls, self.stub, self.db_path = server, calls, stub, db_path

    def webhook(self, target, body=None, event_id=None, secret=WEBHOOK_SECRET):
        body = razorpay_event(target) if body is None else body
        headers = {"X-Razorpay-Signature": sign(secret, body), "X-Razorpay-Event-Id": event_id or target.event_id,
                   "Content-Type": "application/json"}
        return self.server.post(f"/v1/webhooks/razorpay/{MERCHANT}", body, headers)

    def decision_rows(self, event_id):
        with contextlib.closing(sqlite3.connect(self.db_path)) as db:
            return db.execute("SELECT COUNT(*) FROM decisions WHERE merchant=? AND token=?",
                              (MERCHANT, "rzp:" + event_id)).fetchone()[0]


def _mcp_summary(evidence):
    status = evidence["tool_status"]
    healthy = [k for k, v in status.items() if v in ("success", "no_other_transactions")]
    return f"{len(healthy)}/{len(status)} ok ({','.join(MCP_SHORT.get(k, k) for k in status)})"


def _record_pipeline(result, reply, payload):
    decision, detector, critic, evidence = (payload[k] for k in ("decision", "detector", "critic", "evidence"))
    result.actual, result.rule = decision["action"], decision["triggered_rule"]
    result.mcp_tools = _mcp_summary(evidence)
    result.latency_ms = round(payload["latency_ms"]["pipeline"], 1)
    result.timing = {"server_pipeline_ms": result.latency_ms, "round_trip_ms": round(reply.ms, 1)}
    result.deterministic = {
        "detector_score": round(detector["risk_score"], 4), "detector_tier": detector["risk_level"],
        "critic_verdict": critic["verdict"], "critic_adjustment": critic["recommended_adjustment"],
        "critic_counter_evidence": critic["counter_evidence"],
        "supporting_signals": evidence["supporting_fraud_signals"],
        "contradicting_signals": evidence["contradicting_fraud_signals"],
        "tool_status": evidence["tool_status"], "point_in_time_status": payload["point_in_time_status"],
        "execution_mode": payload["execution_mode"], "enforcement_action": payload["enforcement_action"],
        "mcp_velocity_1h": evidence["velocity_1h"], "mcp_account_age_days": evidence["account_age_days"],
        "mcp_known_device_count": evidence["known_device_count"],
    }


def _common_checks(result, reply, payload):
    result.check("webhook accepted (HTTP 200, shadow mode, nothing enforced)",
                 reply.status == 200 and payload["execution_mode"] == "shadow" and payload["enforcement_action"] is None,
                 f"HTTP {reply.status}")
    all_tools = payload["point_in_time_status"] == "verified" and len(payload["evidence"]["tool_status"]) == 5
    result.check("all 5 MCP stdio tools answered from the point-in-time ledger", all_tools,
                 f"point_in_time_status={payload['point_in_time_status']}")


def run_attack_a(ctx, target):
    result = ScenarioResult("A", "Penny-drop probe -> Rs 49,000 drain", "REVIEW|BLOCK")
    reply = ctx.webhook(target)
    payload = reply.json()
    _record_pipeline(result, reply, payload)
    _common_checks(result, reply, payload)
    evidence = payload["evidence"]
    support = evidence["supporting_fraud_signals"]
    result.check("MCP velocity retrieved the probe burst", evidence["velocity_1h"] == 6 and
                 any("attempts in the last hour (retrieved via MCP)" in s for s in support),
                 f"velocity_1h={evidence['velocity_1h']}")
    result.check("MCP device history flags the fresh device on a one-device account",
                 any("new device AND customer has historically used very few devices" in s for s in support))
    result.check("amount flagged against the Rs 1 probe history",
                 any("historical average" in s and "x this customer" in s for s in support))
    result.check("policy gate escalates (REVIEW or BLOCK)", result.actual in ("REVIEW", "BLOCK"),
                 f"{result.actual} via {result.rule}")
    return result


def run_attack_b(ctx, target):
    result = ScenarioResult("B", "Midnight VIP account takeover", "STEP_UP (R4)")
    reply = ctx.webhook(target)
    payload = reply.json()
    _record_pipeline(result, reply, payload)
    _common_checks(result, reply, payload)
    evidence, critic = payload["evidence"], payload["critic"]
    result.check("detector tier is HIGH (precondition for R4)", payload["detector"]["risk_level"] == "HIGH",
                 f"{payload['detector']['risk_level']} score={payload['detector']['risk_score']:.3f}")
    result.check("MCP verified the 600-day clean history",
                 evidence["account_age_days"] == 600 and evidence["prior_chargebacks"] == 0 and
                 evidence["known_device_count"] == 3,
                 f"age={evidence['account_age_days']} chargebacks={evidence['prior_chargebacks']} "
                 f"devices={evidence['known_device_count']}")
    cited = set(critic["counter_evidence"])
    result.check("critic CHALLENGEs citing only verified contradicting signals (>=2)",
                 critic["verdict"] == "CHALLENGE" and len(cited) >= 2 and cited <= set(evidence["contradicting_fraud_signals"]),
                 f"{critic['verdict']} citing {len(cited)} grounded signals")
    result.check("cites the established-account and multi-device counter-signals",
                 any("established account (600 days old" in s for s in cited) and
                 any("device switching is normal" in s for s in cited))
    result.check("gate de-escalates to STEP_UP via R4 instead of a blind BLOCK",
                 result.actual == "STEP_UP" and result.rule == "R4_HIGH_CRITIC_CHALLENGE_STRONG",
                 f"{result.actual} via {result.rule}")
    return result


def run_baseline_c(ctx, target, cohort):
    result = ScenarioResult("C", "Legitimate repeat buyer", "ALLOW")
    reply = ctx.webhook(target)
    payload = reply.json()
    _record_pipeline(result, reply, payload)
    _common_checks(result, reply, payload)
    result.check("known device, normal spend, clean history -> ALLOW via R1",
                 result.actual == "ALLOW" and result.rule == "R1_LOW_ALLOW", f"{result.actual} via {result.rule}")
    actions = {}
    for member in cohort:
        member_reply = ctx.webhook(member)
        action = member_reply.json()["decision"]["action"] if member_reply.status == 200 else f"HTTP{member_reply.status}"
        actions[action] = actions.get(action, 0) + 1
    blocks = actions.get("BLOCK", 0)
    allows = actions.get("ALLOW", 0)
    result.check(f"cohort of {len(cohort)} seeded legitimate buyers: zero false blocks", blocks == 0,
                 f"actions={dict(sorted(actions.items()))}")
    result.deterministic["cohort"] = {"size": len(cohort), "actions": dict(sorted(actions.items())),
                                      "false_block_rate": (blocks / len(cohort)) if cohort else 0.0,
                                      "allow_rate": (allows / len(cohort)) if cohort else 0.0}
    if cohort:
        result.actual += f" (cohort {allows}/{len(cohort)} allow, {blocks} block)"
    return result


def run_attack_d(ctx, target):
    result = ScenarioResult("D", "8-thread webhook replay race + 1 tampered payload", "8x200 identical + 1x409")
    body = razorpay_event(target)
    tampered = razorpay_event(target, amount_inr=target.amount * 100)
    barrier, first_done = threading.Barrier(8), threading.Event()
    replies, errors, tamper_reply = [None] * 8, [], []
    scoped_txn = scoped_id(MERCHANT, target.payment_id)
    before = sum(1 for c in ctx.calls if c == scoped_txn)

    def racer(i):
        try:
            barrier.wait(30)
            replies[i] = ctx.webhook(target, body)
        except BaseException as exc:
            errors.append(repr(exc))
        finally:
            first_done.set()

    def forger():
        first_done.wait(90)  # injected once the first response is committed, while the others still race
        try:
            tamper_reply.append(ctx.webhook(target, tampered))
        except BaseException as exc:
            errors.append(repr(exc))

    threads = [threading.Thread(target=racer, args=(i,), name=f"racer-{i}") for i in range(8)]
    threads.append(threading.Thread(target=forger, name="forger"))
    start = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    wall = (time.perf_counter() - start) * 1000
    good = [r for r in replies if r is not None]
    statuses = sorted(r.status for r in good)
    replayed = sorted(r.headers.get("idempotency-replayed", "?") for r in good)
    identical = len(good) == 8 and all(r.body == good[0].body for r in good)
    conflict = tamper_reply[0] if tamper_reply else None
    runs = sum(1 for c in ctx.calls if c == scoped_txn) - before
    result.check("no thread errors, all 9 requests answered", not errors and len(good) == 8 and conflict is not None,
                 "; ".join(errors) or "9/9 answered")
    result.check("8 simultaneous threads all returned HTTP 200", statuses == [200] * 8, f"statuses={statuses}")
    result.check("8 responses are byte-identical", identical, f"{len(good[0].body) if good else 0} bytes")
    result.check("exactly one computed, seven replayed", replayed == ["false"] + ["true"] * 7, f"replayed={replayed}")
    result.check("pipeline ran exactly once for the event", runs == 1, f"pipeline runs={runs}")
    result.check("exactly one durable decision row for the event id", ctx.decision_rows(target.event_id) == 1)
    result.check("tampered paise amount under the same event id -> HTTP 409",
                 conflict is not None and conflict.status == 409,
                 f"HTTP {conflict.status if conflict else None}")
    if good:
        payload = good[0].json()
        result.actual = f"8x{statuses[0]} identical, 1x{conflict.status if conflict else 'none'}"
        result.rule = "idempotency ledger (409 on changed input)"
        result.mcp_tools = _mcp_summary(payload["evidence"])
        result.deterministic = {"statuses": statuses, "replayed_flags": replayed, "byte_identical": identical,
                                "pipeline_runs": runs, "tamper_status": conflict.status if conflict else None,
                                "decision": payload["decision"]["action"]}
    result.latency_ms = round(wall, 1)
    result.timing = {"race_wall_ms": round(wall, 1), "transport_threads": 8}
    return result


def run_blindspot(ctx, target):
    result = ScenarioResult("B2", "Quiet VIP takeover, no velocity burst (INFO)", "ALLOW (known blind spot)", scored=False)
    reply = ctx.webhook(target)
    payload = reply.json()
    _record_pipeline(result, reply, payload)
    result.check("request answered", reply.status == 200, f"HTTP {reply.status}")
    result.deterministic["note"] = ("Informational. Not scored. The detector sees a tenure-rich account with one new device "
                                    "and one geography mismatch; scenario B needs the velocity burst to reach the HIGH tier.")
    return result


# --------------------------------------------------------------------------------------------------
# Orchestration, scorecard, CLI
# --------------------------------------------------------------------------------------------------
def resolve_backend(requested):
    if requested:
        return requested
    from app import main
    if main.MODEL_PATH.exists():
        from app.models.baseline import load_model
        return load_model(main.MODEL_PATH).backend
    return "logistic_regression"


def start_server(app, transport):
    if transport == "http":
        return HttpServer(app), None
    if transport == "asgi":
        return AsgiServer(app), None
    try:
        return HttpServer(app), None
    except Exception as exc:
        return AsgiServer(app), f"http transport unavailable ({type(exc).__name__}: {exc}); used in-process ASGI"


def run_redteam(backend=None, transport="auto", info_probe=True, cohort_size=24, seed=2026):
    ledger, targets, cohort = build_all(cohort_size, seed)
    with tempfile.TemporaryDirectory(prefix="vajra-redteam-", ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        rows = ledger.write(tmp / "evidence" / "transactions.csv")
        from app import main  # imported lazily so the environment below is in place first
        backend = resolve_backend(backend)
        env = {"AEGIS_EVIDENCE_DIR": str(tmp / "evidence"), "AEGIS_STATE_DIR": str(tmp / "state"),
               "AEGIS_MERCHANT_KEYS": json.dumps({MERCHANT: hashlib.sha256(API_KEY.encode()).hexdigest()}),
               "AEGIS_RAZORPAY_WEBHOOK_SECRETS": json.dumps({MERCHANT: WEBHOOK_SECRET}),
               "AEGIS_RAZORPAY_SHADOW_MODE": "true", "AEGIS_MODEL_BACKEND": backend, "GEMINI_API_KEY": None}
        calls, original, stub, server = [], main.run_pipeline_async, OfflineLLMStub(), None
        stub_client = httpx.AsyncClient(transport=httpx.MockTransport(stub))

        async def counting(txn, *args, **kwargs):
            calls.append(txn.transaction_id)
            return await original(txn, *args, **kwargs)

        with scoped_env(env):
            main.run_pipeline_async = counting
            try:
                server, fallback = start_server(main.app, transport)
                main.app.state.client = stub_client  # the critic/detector now talk to the offline stand-in
                os.environ["GEMINI_API_KEY"] = "offline-stand-in-not-a-real-key"
                ctx = Context(server, calls, stub, tmp / "state" / "decisions.sqlite")
                scored = [run_attack_a(ctx, targets["A"]), run_attack_b(ctx, targets["B"]),
                          run_baseline_c(ctx, targets["C"], cohort), run_attack_d(ctx, targets["D"])]
                info = [run_blindspot(ctx, targets["B2"])] if info_probe else []
                transport_used = server.transport
            finally:
                main.run_pipeline_async = original
                if server is not None:
                    server.close()
                asyncio.run(stub_client.aclose())
    environment = {"backend": backend, "transport": transport_used, "transport_note": fallback,
                   "critic_mode": CRITIC_LABEL, "stand_in_calls": dict(stub.calls), "merchant": MERCHANT,
                   "ledger_rows": rows, "cohort_size": cohort_size, "seed": seed, "network": "none (localhost only)"}
    passed = sum(1 for r in scored if r.passed)
    return {"suite": "VAJRA Adversarial Survival Scorecard", "environment": environment,
            "summary": {"scored_scenarios": len(scored), "passed": passed, "all_passed": passed == len(scored)},
            "scenarios": [_as_dict(r) for r in scored], "info_probes": [_as_dict(r) for r in info]}


def _as_dict(r):
    return {"id": r.sid, "title": r.title, "scored": r.scored, "expected": r.expected, "actual": r.actual,
            "triggered_rule": r.rule, "mcp_tools": r.mcp_tools, "latency_ms": r.latency_ms, "passed": r.passed,
            "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in r.checks],
            "deterministic": r.deterministic, "timing": r.timing}


def verdict_fingerprint(scorecard):
    """Everything that must be identical between two runs (latency and transport excluded)."""
    return json.dumps([{k: s[k] for k in ("id", "passed", "expected", "actual", "triggered_rule", "mcp_tools",
                                           "deterministic")} for s in scorecard["scenarios"] + scorecard["info_probes"]],
                      sort_keys=True)


def render(scorecard, verbose=True):
    rows = scorecard["scenarios"] + scorecard["info_probes"]
    header = ("Scenario", "Expected", "Actual", "Triggered Rule", "MCP Tools Used", "ms", "Result")
    table = [header]
    for s in rows:
        result = "INFO" if not s["scored"] else ("PASS" if s["passed"] else "FAIL")
        table.append((f"{s['id']} {s['title']}", s["expected"], s["actual"], s["triggered_rule"], s["mcp_tools"],
                      "-" if s["latency_ms"] is None else f"{s['latency_ms']:.1f}", result))
    widths = [max(len(str(r[i])) for r in table) for i in range(len(header))]
    line = "+-" + "-+-".join("-" * w for w in widths) + "-+"
    env, out = scorecard["environment"], []
    out += ["", "VAJRA ADVERSARIAL SURVIVAL SCORECARD", line]
    for index, row in enumerate(table):
        out.append("| " + " | ".join(str(c).ljust(w) for c, w in zip(row, widths)) + " |")
        if index == 0:
            out.append(line)
    out.append(line)
    if verbose:
        for s in rows:
            out.append(f"\n[{s['id']}] {s['title']}")
            for c in s["checks"]:
                out.append(f"   {'ok  ' if c['ok'] else 'FAIL'} {c['name']}" + (f"  [{c['detail']}]" if c["detail"] else ""))
            det = s["deterministic"]
            if det.get("detector_tier"):
                out.append(f"   detector {det['detector_tier']} ({det['detector_score']}) | critic {det['critic_verdict']}"
                           f" -> {det['critic_adjustment']} | signals for/against: "
                           f"{len(det['supporting_signals'])}/{len(det['contradicting_signals'])}")
    summary = scorecard["summary"]
    out += ["", f"{summary['passed']}/{summary['scored_scenarios']} scored scenarios passed"
            f" | backend={env['backend']} | transport={env['transport']} | ledger rows={env['ledger_rows']}",
            f"Critic: {env['critic_mode']}; stand-in calls={env['stand_in_calls']}"]
    if env["transport_note"]:
        out.append("Note: " + env["transport_note"])
    out.append("Isolation: temp ledger + temp retry store, localhost only, repo CSVs untouched.")
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend", choices=["logistic_regression", "dev_hist_gb", "xgboost"], default=None,
                        help="model backend (default: the trusted artifact's, else logistic_regression)")
    parser.add_argument("--transport", choices=["auto", "http", "asgi"], default="auto",
                        help="http = real localhost sockets via uvicorn; asgi = in-process; auto = http, else asgi")
    parser.add_argument("--out", type=Path, default=ROOT / "artifacts" / "redteam_scorecard.json")
    parser.add_argument("--cohort", type=int, default=24, help="size of the seeded legitimate-buyer cohort")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--no-info", action="store_true", help="skip the unscored blind-spot probe")
    parser.add_argument("--quiet", action="store_true", help="table only, no per-check lines")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")
    with quiet_stderr_fd() as outcome:
        scorecard = run_redteam(args.backend, args.transport, not args.no_info, args.cohort, args.seed)
        outcome["failed"] = not scorecard["summary"]["all_passed"]  # keep subprocess logs when something failed
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(scorecard, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    print(render(scorecard, verbose=not args.quiet))
    print(f"Scorecard saved: {args.out}")
    return 0 if scorecard["summary"]["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())