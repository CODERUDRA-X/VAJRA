# FILE: app/policy/gate.py

"""
VAJRA / AEGIS-SWARM Razorpay Edition
Deterministic policy gate with an optional high-value ATO action floor.

No LLM calls occur in this module.

The ATO guard is disabled by default for backward compatibility.

Environment:
    AEGIS_ATO_GUARD=true

Explicit invocation:
    decide(txn, detector, critic, evidence, ato_guard=True)

The guard changes only otherwise-ALLOW decisions. It never relaxes
an existing STEP_UP, REVIEW, or BLOCK decision.

Cost constants are evaluation assumptions, not measured merchant losses.
"""

from __future__ import annotations

import os
from typing import Protocol

from app.schemas.decision import PolicyAction, PolicyDecision
from app.schemas.evidence import CriticReview, EvidencePacket
from app.schemas.risk import DetectorOutput


class DecisionSubject(Protocol):
    transaction_id: str
    customer_id: str
    is_fraud: int | None


FRAUD_MISS_COST_INR = 10_000.0
FALSE_POSITIVE_COST_INR = 500.0
STEP_UP_FRICTION_COST_INR = 50.0
REVIEW_OPERATIONAL_COST_INR = 120.0

ATO_GUARD_ENV = "AEGIS_ATO_GUARD"
ATO_GUARD_MIN_AMOUNT_INR = 25_000.0

RULE_DESCRIPTIONS = {
    "R1_LOW_ALLOW": (
        "risk_level=LOW -> ALLOW "
        "(default path, no intervention needed)"
    ),
    "R2_MEDIUM_ALLOW_CONFIRMED_LOW": (
        "risk_level=MEDIUM but Critic recommends LOW with "
        "CHALLENGE verdict and a grounded citation -> ALLOW "
        "(Critic-verified false positive)"
    ),
    "R3_MEDIUM_STEP_UP": (
        "risk_level=MEDIUM -> STEP_UP "
        "(default: request additional verification)"
    ),
    "R4_HIGH_CRITIC_CHALLENGE_STRONG": (
        "risk_level=HIGH, Critic CHALLENGE with "
        "recommended_adjustment<=MEDIUM and >=2 contradicting "
        "signals -> STEP_UP (evidence-supported de-escalation, "
        "still verified not silently allowed)"
    ),
    "R5_HIGH_INSUFFICIENT_EVIDENCE": (
        "risk_level=HIGH, Critic verdict=INSUFFICIENT_EVIDENCE "
        "-> REVIEW (human judgment needed, system will not guess)"
    ),
    "R6_HIGH_CONFIRMED": (
        "risk_level=HIGH, Critic CONFIRM or unresolved CHALLENGE "
        "-> BLOCK"
    ),
    "R7_CRITICAL_INSUFFICIENT_EVIDENCE": (
        "risk_level=CRITICAL, Critic verdict=INSUFFICIENT_EVIDENCE "
        "-> REVIEW (even at CRITICAL, the system escalates to a "
        "human rather than guessing when evidence is too thin)"
    ),
    "R8_CRITICAL_DEFAULT": (
        "risk_level=CRITICAL -> BLOCK "
        "(default path; even a Critic CHALLENGE does not fully "
        "reverse a CRITICAL-tier score, at most escalates to "
        "REVIEW -- see R9)"
    ),
    "R9_CRITICAL_STRONG_CHALLENGE": (
        "risk_level=CRITICAL, Critic CHALLENGE with "
        "recommended_adjustment<=MEDIUM AND >=3 contradicting "
        "signals -> REVIEW (strong contradicting evidence "
        "downgrades BLOCK to human REVIEW, never all the way "
        "to ALLOW/STEP_UP at this tier)"
    ),
}


def ato_guard_enabled() -> bool:
    """Read the opt-in feature flag without caching environment state."""
    raw = os.getenv(ATO_GUARD_ENV, "false").strip().lower()

    if raw in {"1", "true", "yes", "on"}:
        return True

    if raw in {"0", "false", "no", "off", ""}:
        return False

    raise ValueError(
        f"{ATO_GUARD_ENV} must be a boolean configuration value"
    )


def requires_ato_step_up(txn: DecisionSubject) -> bool:
    """
    Identify transactions requiring the additional verification floor.

    getattr preserves compatibility with minimal DecisionSubject objects
    used by older evaluation code and unit tests.
    """
    new_device = getattr(txn, "new_device", False)
    geo_mismatch = getattr(txn, "geo_mismatch", False)
    amount = getattr(txn, "amount_inr", None)

    if amount is None:
        return False

    return bool(
        new_device
        and geo_mismatch
        and amount >= ATO_GUARD_MIN_AMOUNT_INR
    )


def _cost_for_action(
    action: PolicyAction,
    is_actually_fraud: bool | None,
) -> float:
    """
    Compute evaluation cost when ground truth is available.

    The step-up cost assumes additional verification resolves the
    transaction correctly. This is a modeling assumption, not evidence
    that all verification challenges prevent fraud.
    """
    if is_actually_fraud is None:
        return 0.0

    if action == "BLOCK":
        return (
            0.0
            if is_actually_fraud
            else FALSE_POSITIVE_COST_INR
        )

    if action == "ALLOW":
        return (
            FRAUD_MISS_COST_INR
            if is_actually_fraud
            else 0.0
        )

    if action == "STEP_UP":
        return STEP_UP_FRICTION_COST_INR

    if action == "REVIEW":
        return REVIEW_OPERATIONAL_COST_INR

    return 0.0


def decide(
    txn: DecisionSubject,
    detector: DetectorOutput,
    critic: CriticReview,
    evidence: EvidencePacket | None = None,
    *,
    ato_guard: bool | None = None,
) -> PolicyDecision:
    """
    Deterministically select an action using the original R1-R9 rules.

    ato_guard:
        None  -> read AEGIS_ATO_GUARD
        False -> original policy
        True  -> enforce the high-value ATO action floor

    The calibrated detector probability and original detector tier
    are retained for auditability.
    """
    level = detector.risk_level
    verdict = critic.verdict
    adjustment = critic.recommended_adjustment

    if (
        detector.transaction_id != txn.transaction_id
        or critic.transaction_id != txn.transaction_id
    ):
        raise ValueError(
            "Decision inputs refer to different transactions"
        )

    if evidence is not None and (
        evidence.transaction_id != txn.transaction_id
        or evidence.customer_id != txn.customer_id
    ):
        raise ValueError("Evidence identity mismatch")

    observed = (
        set(evidence.contradicting_fraud_signals)
        if evidence is not None
        else set()
    )

    citations = observed.intersection(critic.counter_evidence)
    n_contradicting = len(citations)

    action: PolicyAction
    rule: str

    if level == "LOW":
        action, rule = "ALLOW", "R1_LOW_ALLOW"

    elif level == "MEDIUM":
        if (
            verdict == "CHALLENGE"
            and adjustment == "LOW"
            and n_contradicting >= 1
        ):
            action, rule = (
                "ALLOW",
                "R2_MEDIUM_ALLOW_CONFIRMED_LOW",
            )
        else:
            action, rule = "STEP_UP", "R3_MEDIUM_STEP_UP"

    elif level == "HIGH":
        if verdict == "INSUFFICIENT_EVIDENCE":
            action, rule = (
                "REVIEW",
                "R5_HIGH_INSUFFICIENT_EVIDENCE",
            )
        elif (
            verdict == "CHALLENGE"
            and adjustment in ("LOW", "MEDIUM")
            and n_contradicting >= 2
        ):
            action, rule = (
                "STEP_UP",
                "R4_HIGH_CRITIC_CHALLENGE_STRONG",
            )
        else:
            action, rule = "BLOCK", "R6_HIGH_CONFIRMED"

    else:
        if verdict == "INSUFFICIENT_EVIDENCE":
            action, rule = (
                "REVIEW",
                "R7_CRITICAL_INSUFFICIENT_EVIDENCE",
            )
        elif (
            verdict == "CHALLENGE"
            and adjustment in ("LOW", "MEDIUM")
            and n_contradicting >= 3
        ):
            action, rule = (
                "REVIEW",
                "R9_CRITICAL_STRONG_CHALLENGE",
            )
        else:
            action, rule = "BLOCK", "R8_CRITICAL_DEFAULT"

    if ato_guard is None:
        enabled = ato_guard_enabled()
    elif isinstance(ato_guard, bool):
        enabled = ato_guard
    else:
        raise TypeError("ato_guard must be bool or None")

    guard_applied = (
        enabled
        and action == "ALLOW"
        and requires_ato_step_up(txn)
    )

    original_rule = rule

    if guard_applied:
        action = "STEP_UP"
        rule = "R3_MEDIUM_STEP_UP"

    is_actually_fraud = (
        bool(txn.is_fraud)
        if txn.is_fraud is not None
        else None
    )

    est_cost = _cost_for_action(action, is_actually_fraud)

    if guard_applied:
        rule_description = (
            "ATO_GUARD: high-value new-device and geographic "
            "mismatch requires a minimum STEP_UP action. "
            f"Original rule: {original_rule}. "
            "Effective policy floor: MEDIUM. "
            "Detector probability retained unchanged."
        )
    else:
        rule_description = RULE_DESCRIPTIONS[rule]

    reasoning = (
        f"Detector assigned {level} "
        f"(score={detector.risk_score:.2f}). "
        f"Critic verdict: {verdict} "
        f"(recommended: {adjustment}). "
        f"Distinct grounded counter-signals: {n_contradicting}. "
        f"Rule triggered: {rule_description}"
    )

    return PolicyDecision(
        transaction_id=txn.transaction_id,
        action=action,
        triggered_rule=rule,
        final_risk_score=detector.risk_score,
        critic_verdict=verdict,
        reasoning=reasoning,
        estimated_cost_inr=est_cost,
    )