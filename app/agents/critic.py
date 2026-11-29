"""Symmetric critic with tier consistency and evidence-bound citations."""
import asyncio
import json
from typing import Literal

from pydantic import Field

from app.agents._llm_timeout import StructuredOutput, ProviderFailure, audit, generate
from app.schemas.evidence import CriticReview
from app.schemas.risk import RiskLevel


class _Review(StructuredOutput):
    verdict: Literal["CHALLENGE", "CONFIRM", "INSUFFICIENT_EVIDENCE"]
    recommended_adjustment: RiskLevel
    counter_evidence: list[str] = Field(max_length=16)
    supporting_evidence_acknowledged: list[str] = Field(max_length=16)
    critic_reasoning: str = Field(min_length=1, max_length=1200)


async def challenge_async(txn, detector_output, evidence, client=None):
    tier = detector_output.risk_level
    for_risk = evidence.supporting_fraud_signals
    against = evidence.contradicting_fraud_signals
    prompt = ("Independently assess the assigned risk tier. CHALLENGE may raise or lower risk, "
              "and must change tier. Cite exact signals from the corresponding list. "
              "CONFIRM and INSUFFICIENT_EVIDENCE retain the tier. "
              + json.dumps({"tier": tier, "score": detector_output.risk_score,
                            "supporting": for_risk, "contradicting": against,
                            "tool_status": evidence.tool_status}))
    try:
        review, attempts = await generate(prompt, _Review, client=client)
        levels = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
        delta = levels.index(review.recommended_adjustment) - levels.index(tier)
        counter = set(review.counter_evidence)
        support = set(review.supporting_evidence_acknowledged)
        if (not counter <= set(against) or not support <= set(for_risk)
                or len(counter) != len(review.counter_evidence)
                or len(support) != len(review.supporting_evidence_acknowledged)
                or (review.verdict == "CHALLENGE") != bool(delta)
                or (delta < 0 and not counter) or (delta > 0 and not support)):
            raise ProviderFailure("inconsistent_review", attempts)
        return CriticReview(transaction_id=txn.transaction_id, **review.model_dump(),
                            execution=audit("gemini", attempts))
    except ProviderFailure as exc:
        return CriticReview(transaction_id=txn.transaction_id, verdict="INSUFFICIENT_EVIDENCE",
                            recommended_adjustment=tier, counter_evidence=[],
                            supporting_evidence_acknowledged=[], critic_reasoning="Live critic unavailable.",
                            execution=audit("fallback", exc.attempts, exc.reason))


def challenge(txn, detector_output, evidence):
    return asyncio.run(challenge_async(txn, detector_output, evidence))
