"""ASGI lifecycle for the AEGIS payment risk service."""
import asyncio
import json
import os
import time
from collections import OrderedDict, deque
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import hashlib

from fastapi import Depends, Header, Response
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from app.schemas.merchant import EvaluateRequest, PipelineResponse, PortfolioMetrics
from app.services.merchant import MerchantStore, scoped_id

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from app.integrations import razorpay_webhook as rzp
from app.mcp.client import EvidencePool, EvidenceUnavailable, USE_REAL_MCP
from app.models.baseline import load_model, train_baseline
from app.schemas.transaction import Transaction
from app.services.data_split import load_splits
from app.services.risk_engine import run_pipeline_async

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / "models" / "baseline_model.pkl"
EVAL_REPORT_PATH = ROOT / "evaluation_results" / "evaluation_report.json"


def get_model():
    backend = os.getenv("AEGIS_MODEL_BACKEND", "dev_hist_gb")
    if MODEL_PATH.exists():
        model = load_model(MODEL_PATH)
        if model.backend != backend:
            raise ValueError("Configured backend differs from trusted model artifact")
        if getattr(model, "calibrator", None) is not None:
            return model
    splits = load_splits()
    return train_baseline(splits["train"], backend=backend, validation=splits["val"])


class RateWindow:
    """Exact per-worker sliding minute window, accessed only on the ASGI loop."""

    def __init__(self):
        self.clients = OrderedDict()

    def check(self, key, limit):
        now = time.monotonic()
        while self.clients and next(iter(self.clients.values()))[-1] <= now - 60:
            self.clients.popitem(last=False)
        if key not in self.clients and len(self.clients) >= 8192:
            raise HTTPException(503, "Rate limiter at capacity")
        times = self.clients.setdefault(key, deque())
        while times and times[0] <= now - 60:
            times.popleft()
        if len(times) >= limit:
            raise HTTPException(429, "Request limit reached", headers={"Retry-After": "60"})
        times.append(now)
        self.clients.move_to_end(key)


@asynccontextmanager
async def lifespan(app):
    if not USE_REAL_MCP:
        raise RuntimeError("The API requires the MCP SDK")
    pool = EvidencePool(int(os.getenv("AEGIS_MCP_POOL_SIZE", "1")),
                        float(os.getenv("AEGIS_MCP_POOL_TIMEOUT", "10")))
    app.state.model = await asyncio.to_thread(get_model)
    app.state.merchants = MerchantStore(os.getenv("AEGIS_MERCHANT_KEYS", "{}"),
        os.getenv("AEGIS_STATE_DIR", str(Path.home() / ".aegis")))
    if os.getenv("AEGIS_EVIDENCE_DIR") and not app.state.merchants.keys:
        raise ValueError("Private evidence directory requires merchant authentication")
    app.state.razorpay_secrets = rzp.parse_webhook_secrets(
        os.getenv("AEGIS_RAZORPAY_WEBHOOK_SECRETS", "{}"), app.state.merchants.keys)
    shadow_flag = os.getenv("AEGIS_RAZORPAY_SHADOW_MODE", "true").strip().lower()
    if shadow_flag not in {"true", "false"}:
        raise ValueError("AEGIS_RAZORPAY_SHADOW_MODE must be true or false")
    app.state.razorpay_shadow = shadow_flag == "true"
    app.state.window = RateWindow()
    capacity = int(os.getenv("AEGIS_API_CONCURRENCY", "16"))
    if not 1 <= capacity <= 256:
        raise ValueError("Invalid API concurrency")
    app.state.capacity = asyncio.Semaphore(capacity)
    async with pool, AsyncExitStack() as stack:
        app.state.pool = pool
        app.state.client = None
        if os.getenv("GEMINI_API_KEY"):
            try:
                app.state.client = await stack.enter_async_context(httpx.AsyncClient())
            except (ImportError, ValueError):
                # The provider wrapper emits an audited transport_configuration fallback.
                app.state.client = None
        yield


app = FastAPI(title="AEGIS-SWARM Risk Operations API", lifespan=lifespan)
app.add_middleware(CORSMiddleware,
                   allow_origins=[url for url in ["http://localhost:3000", os.getenv("FRONTEND_URL")] if url],
                   allow_methods=["GET", "POST"], allow_headers=["*"], allow_credentials=True)


@asynccontextmanager
async def admission(request, route, limit):
    state = request.app.state
    state.window.check((request.client.host if request.client else "unknown", route), limit)
    if state.capacity.locked():
        raise HTTPException(503, "Analysis capacity reached", headers={"Retry-After": "1"})
    async with state.capacity:
        yield


async def analyze(state, txn, live, shadow=True, merchant=None):
    lookup = txn
    if merchant:
        lookup = txn.model_copy(update={field: scoped_id(merchant, getattr(txn, field))
                                for field in ("transaction_id", "customer_id")})
    elif any(getattr(txn, f).startswith("merchant.") for f in ("transaction_id", "customer_id")):
        raise HTTPException(422, "Reserved evidence namespace")
    try:
        result = await run_pipeline_async(lookup, state.model, use_llm_detector=live,
                                          use_llm_critic=live, evidence_pool=state.pool,
                                          client=state.client)
    except EvidenceUnavailable as exc:
        raise HTTPException(503, "Evidence service unavailable", headers={"Retry-After": "1"}) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(502, "Could not validate pipeline inputs or evidence") from exc
    components = {name: getattr(result, name).model_copy(update={"transaction_id": txn.transaction_id})
                  for name in ("detector", "evidence", "critic", "decision")}
    components["evidence"] = components["evidence"].model_copy(update={"customer_id": txn.customer_id})
    statuses = result.evidence.tool_status.values()
    complete = bool(statuses) and all(v in {"success", "no_other_transactions"} for v in statuses)
    calibrated = getattr(state.model, "calibrator", None) is not None
    return PipelineResponse(transaction=txn, **components, execution_mode="shadow" if shadow else "enforce",
        enforcement_action=None if shadow else result.decision.action, as_of=txn.timestamp,
        point_in_time_status="undated" if txn.timestamp is None else "verified" if complete else "partial",
        latency_ms=result.latency_ms, evaluated_gmv_inr=txn.amount_inr,
        calibration={"method": "platt" if calibrated else "none", "validation_rows": state.model.calibration_rows,
                     "raw_probability": result.raw_probability,
                     "calibrated_probability": result.detector.risk_score})


merchant_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def merchant_identity(request: Request, key: str | None = Depends(merchant_header)):
    return request.app.state.merchants.authenticate(key)


@app.post("/v1/evaluate-transaction", response_model=PipelineResponse)
async def evaluate_transaction(request: Request, payload: EvaluateRequest,
                               merchant: str = Depends(merchant_identity),
                               idempotency_key: str = Header(alias="Idempotency-Key", min_length=1,
                                   max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")):
    txn = payload.transaction
    if txn.is_fraud is not None or txn.timestamp is None:
        raise HTTPException(422, "Merchant inference requires an event timestamp and excludes ground truth")
    state = request.app.state
    state.window.check((merchant, "evaluate"), 240)

    async def compute():
        if state.capacity.locked():
            raise HTTPException(503, "Analysis capacity reached", headers={"Retry-After": "1"})
        async with state.capacity:
            return await analyze(state, txn, True, payload.shadow_mode, merchant)

    body, replayed = await state.merchants.evaluate(merchant, idempotency_key, payload.model_dump(mode="json"), compute)
    return Response(body, media_type="application/json", headers={"Idempotency-Replayed": str(replayed).lower(),
                                                                 "Cache-Control": "no-store"})


@app.post("/v1/webhooks/razorpay/{merchant_id}")
async def razorpay_webhook(request: Request, merchant_id: str,
                           signature: str | None = Header(default=None, alias="X-Razorpay-Signature"),
                           event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id")):
    state = request.app.state
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > rzp.MAX_BODY_BYTES:
        raise HTTPException(413, "Webhook body too large")
    raw_body = await request.body()  # exact bytes, read BEFORE any JSON decoding
    if len(raw_body) > rzp.MAX_BODY_BYTES:
        raise HTTPException(413, "Webhook body too large")
    secret = state.razorpay_secrets.get(merchant_id)
    # Always run the constant-time check so unknown merchants and bad signatures are indistinguishable.
    valid = rzp.verify_signature(secret or "unconfigured-merchant", raw_body, signature)
    if secret is None or not valid:
        raise HTTPException(401, "Invalid webhook signature")
    state.window.check((merchant_id, "razorpay"), 240)
    if not event_id or not rzp.EVENT_ID_PATTERN.fullmatch(event_id):
        raise HTTPException(400, "A valid X-Razorpay-Event-Id header is required")
    try:
        txn, defaulted = rzp.map_event(rzp.parse_event(raw_body))
    except rzp.Ignored as ignored:
        return JSONResponse({"status": "ignored", "reason": ignored.reason}, headers={"Cache-Control": "no-store"})
    except rzp.Malformed as exc:
        raise HTTPException(422, f"Malformed Razorpay payload: {exc}") from exc
    shadow = state.razorpay_shadow
    fingerprint = {"source": "razorpay", "event_id": event_id,
                   "raw_body_sha256": hashlib.sha256(raw_body).hexdigest()}

    async def compute():
        if state.capacity.locked():
            raise HTTPException(503, "Analysis capacity reached", headers={"Retry-After": "1"})
        async with state.capacity:
            return await analyze(state, txn, True, shadow, merchant_id)

    body, replayed = await state.merchants.evaluate(merchant_id, "rzp:" + event_id, fingerprint, compute)
    return Response(body, media_type="application/json",
                    headers={"Idempotency-Replayed": str(replayed).lower(), "Cache-Control": "no-store",
                             "X-Vajra-Defaulted-Fields": ",".join(defaulted)})


@app.get("/api/health")
async def health(request: Request):
    pool = request.app.state.pool
    alive = sum(bool(s.owner and not s.owner.done()) for s in pool.slots)
    return {"status": "ok" if alive == len(pool.slots) else "degraded",
            "service": "AEGIS-SWARM Razorpay Edition", "mcp_sessions": alive,
            "mcp_pool_size": len(pool.slots), "model_backend": request.app.state.model.backend}


@app.post("/api/analyze", response_model=PipelineResponse)
async def analyze_transaction(request: Request, transaction: Transaction):
    if request.app.state.merchants.keys:
        raise HTTPException(403, "Public demo requires a separate deployment")
    if transaction.is_fraud is not None:
        raise HTTPException(422, "Ground truth is accepted only for batch evaluation")
    async with admission(request, "single", 20):
        return await analyze(request.app.state, transaction, True)


@app.post("/api/analyze/batch")
async def analyze_batch(request: Request, transactions: list[Transaction]):
    if request.app.state.merchants.keys:
        raise HTTPException(403, "Public demo requires a separate deployment")
    if len(transactions) > 500:
        raise HTTPException(400, "Batch size limited to 500 transactions")
    async with admission(request, "batch", 5):
        results = []
        for txn in transactions:
            try:
                results.append(await analyze(request.app.state, txn, False))
            except HTTPException as exc:
                results.append({"transaction_id": txn.transaction_id, "error": exc.detail, "status": exc.status_code})
        return {"results": results, "note": "Batch analysis uses deterministic agents."}


@app.get("/api/evaluation")
def get_evaluation_report():
    if not EVAL_REPORT_PATH.is_file():
        raise HTTPException(404, "Evaluation report unavailable")
    with EVAL_REPORT_PATH.open(encoding="utf-8") as stream:
        return json.load(stream)

@app.get("/api/portfolio", response_model=PortfolioMetrics)
def portfolio():
    report = get_evaluation_report()
    pipeline = report["aegis_swarm_pipeline"]
    payments = pipeline["payments"]
    calibration = report["baseline_only"]["calibration"]
    return PortfolioMetrics(test_rows=pipeline["n_test"], currency="INR", backend=report["model_backend"],
        average_precision=payments["scores"]["pr_auc_average_precision"], roc_auc=payments["scores"]["roc_auc"],
        hard_block_recall=pipeline["binary_metrics_block_vs_rest"]["recall"],
        legitimate_blocked_gmv=payments["legitimate_blocked_gmv"],
        r4_challenged_gmv=payments["r4_legit_gmv_challenged_instead_of_blocked"],
        expected_loss_saved=payments["scenario"]["expected_loss_saved"],
        raw_brier=calibration["raw_brier"], calibrated_brier=calibration["calibrated_brier"])
