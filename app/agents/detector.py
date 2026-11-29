import asyncio
import json
import math
import os
from pydantic import Field

from app.schemas.transaction import Transaction
from app.schemas.risk import DetectorOutput, RiskLevel
from app.agents._llm_timeout import ProviderFailure, StructuredOutput, audit, generate


class _DetectorExplanation(StructuredOutput):
    """LLM-only output contract -- explanation text, NOT the risk decision itself."""
    fraud_hypothesis: str = Field(min_length=1, max_length=800)
    signals: list[str] = Field(min_length=1, max_length=8)


# Fixed, disclosed thresholds mapping continuous risk_score to a discrete
# risk_level. Defined here (not inside the LLM prompt) so the mapping is
# deterministic and auditable -- the exact same thresholds the Policy
# Gate calibrates against (see policy/gate.py for the shared source).
RISK_LEVEL_THRESHOLDS = {
    "LOW": 0.0,
    "MEDIUM": 0.35,
    "HIGH": 0.60,
    "CRITICAL": 0.85,
}


def score_to_level(risk_score: float) -> RiskLevel:
    """Deterministic score -> level mapping. No LLM involved."""
    if not math.isfinite(risk_score) or not 0 <= risk_score <= 1:
        raise ValueError("Invalid model probability")
    if risk_score >= RISK_LEVEL_THRESHOLDS["CRITICAL"]:
        return "CRITICAL"
    if risk_score >= RISK_LEVEL_THRESHOLDS["HIGH"]:
        return "HIGH"
    if risk_score >= RISK_LEVEL_THRESHOLDS["MEDIUM"]:
        return "MEDIUM"
    return "LOW"


def _build_raw_signals(txn: Transaction, risk_score: float) -> list[str]:
    """
    Deterministic, code-computed candidate signals -- computed BEFORE the
    LLM call so the model has real numbers to cite rather than having to
    invent plausible-sounding ones. The LLM's job is to select/phrase the
    relevant subset, not fabricate values.
    """
    signals = []
    if txn.velocity_1h >= 2:
        signals.append(f"{txn.velocity_1h} attempts in the last hour")
    if txn.new_device:
        signals.append("transaction from an unrecognized device")
    if txn.geo_mismatch:
        signals.append("IP geography does not match billing location")
    if txn.billing_shipping_mismatch:
        signals.append("billing and shipping addresses do not match")
    if txn.failed_attempts_prior >= 1:
        signals.append(f"{txn.failed_attempts_prior} failed attempt(s) immediately prior")
    if txn.account_age_days < 30:
        signals.append(f"account is only {txn.account_age_days} days old")
    if txn.prior_chargebacks > 0:
        signals.append(f"{txn.prior_chargebacks} prior chargeback(s) on this account")
    if txn.amount_inr > 20000:
        signals.append(f"high transaction value (₹{txn.amount_inr:,.2f})")
    if not signals:
        signals.append("no strong individual risk signals; score reflects overall pattern")
    return signals


async def explain_async(txn, risk_score, use_llm=True, model_source=None, client=None):
    tier = score_to_level(risk_score)
    raw = _build_raw_signals(txn, risk_score)
    explanation = f"Model score {risk_score:.3f} ({tier}). " + "; ".join(raw)
    signals = raw
    execution = audit("deterministic")
    if use_llm:
        prompt = ("Explain this model score briefly. Copy applicable signals verbatim from the list. "
                  + json.dumps({"score": risk_score, "tier": tier, "signals": raw}))
        try:
            result, attempts = await generate(prompt, _DetectorExplanation, client=client)
            if len(set(result.signals)) != len(result.signals) or not set(result.signals) <= set(raw):
                raise ProviderFailure("unsupported_signals", attempts)
            explanation, signals = result.fraud_hypothesis, result.signals
            execution = audit("gemini", attempts)
        except ProviderFailure as exc:
            execution = audit("fallback", exc.attempts, exc.reason)
    return DetectorOutput(transaction_id=txn.transaction_id, risk_score=risk_score,
                          risk_level=tier, signals=signals, fraud_hypothesis=explanation,
                          model_source=model_source or os.getenv("AEGIS_MODEL_BACKEND", "dev_hist_gb"),
                          execution=execution)


def explain_detection(txn, risk_score, use_llm=True):
    return asyncio.run(explain_async(txn, risk_score, use_llm))
