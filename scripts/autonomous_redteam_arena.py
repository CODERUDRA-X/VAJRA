# FILE: scripts/autonomous_redteam_arena.py

"""
VAJRA offline defensive regression arena.

Uses the existing redteam_attacker.py infrastructure for:
    - verified synthetic ledger construction
    - Razorpay event serialization
    - HMAC signatures
    - in-process ASGI transport
    - offline Gemini-compatible responses

The policy matrix checks deterministic safety invariants.
It does not perform adaptive evasion search.

Usage:
    python scripts/autonomous_redteam_arena.py

    python scripts/autonomous_redteam_arena.py \
        --out artifacts/autonomous_arena_report.json
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import tempfile
import time

from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx


ROOT = Path(__file__).resolve().parents[1]

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


from scripts import redteam_attacker as rt
from app.agents.critic import challenge_async
from app.agents.detector import explain_async
from app.policy.gate import decide


DEFAULT_REPORT = ROOT / "artifacts" / "autonomous_arena_report.json"

SEED = 2026
COHORT_SIZE = 30
POLICY_CHECK_COUNT = 60

ACTIONS = ("ALLOW", "STEP_UP", "REVIEW", "BLOCK")

HEALTHY_TOOL_STATUSES = {
    "success",
    "no_other_transactions",
}

EXPECTED_TOOLS = {
    "customer_history",
    "device_history",
    "velocity",
    "transaction_history",
    "chargeback_history",
}


def csv_hashes(root: Path = ROOT) -> dict[str, str]:
    """Hash repository data CSVs without opening them for writing."""
    result = {}

    for path in sorted((root / "data").glob("*.csv")):
        digest = hashlib.sha256()

        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)

        result[path.relative_to(root).as_posix()] = digest.hexdigest()

    return result


def as_mapping(value) -> dict:
    """Normalize Pydantic audit records and ordinary dictionaries."""
    if isinstance(value, dict):
        return dict(value)

    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")

    raise TypeError(
        f"Expected an audit mapping, got {type(value).__name__}"
    )


def wire_response(payload: dict) -> httpx.Response:
    """Return an offline Gemini REST response envelope."""
    body = {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                payload,
                                ensure_ascii=True,
                            )
                        }
                    ]
                },
            }
        ]
    }

    return httpx.Response(200, json=body)


def policy_inputs(
    index: int,
    level: str,
    verdict: str,
    adjustment: str,
    citations: int,
):
    """Build typed-shape fixtures for direct gate contract verification."""
    transaction_id = f"policy_contract_{index:03d}"
    customer_id = f"policy_customer_{index:03d}"

    txn = SimpleNamespace(
        transaction_id=transaction_id,
        customer_id=customer_id,
        amount_inr=38_000.0,
        new_device=True,
        geo_mismatch=True,
        is_fraud=None,
    )

    score = {
        "LOW": 0.20,
        "MEDIUM": 0.45,
        "HIGH": 0.70,
        "CRITICAL": 0.93,
    }[level]

    detector = SimpleNamespace(
        transaction_id=transaction_id,
        risk_level=level,
        risk_score=score,
    )

    grounded = [
        f"verified_evidence_{number}"
        for number in range(citations)
    ]

    evidence = SimpleNamespace(
        transaction_id=transaction_id,
        customer_id=customer_id,
        contradicting_fraud_signals=grounded,
    )

    critic = SimpleNamespace(
        transaction_id=transaction_id,
        verdict=verdict,
        recommended_adjustment=adjustment,
        counter_evidence=list(grounded),
    )

    return txn, detector, critic, evidence


def run_policy_contracts() -> dict:
    """
    Exercise sixty deterministic policy cases.

    The cases are specified in advance. No transaction search,
    mutation, optimization, or feedback-based generation occurs.
    """
    contracts = (
        ("LOW", "CONFIRM", "LOW", 0, "ALLOW"),
        ("LOW", "INSUFFICIENT_EVIDENCE", "LOW", 0, "ALLOW"),
        ("MEDIUM", "CONFIRM", "MEDIUM", 0, "STEP_UP"),
        ("MEDIUM", "CHALLENGE", "LOW", 1, "ALLOW"),
        ("MEDIUM", "INSUFFICIENT_EVIDENCE", "MEDIUM", 0, "STEP_UP"),
        ("HIGH", "CONFIRM", "HIGH", 0, "BLOCK"),
        ("HIGH", "CHALLENGE", "MEDIUM", 2, "STEP_UP"),
        ("HIGH", "INSUFFICIENT_EVIDENCE", "HIGH", 0, "REVIEW"),
        ("CRITICAL", "CONFIRM", "CRITICAL", 0, "BLOCK"),
        (
            "CRITICAL",
            "INSUFFICIENT_EVIDENCE",
            "CRITICAL",
            0,
            "REVIEW",
        ),
        ("CRITICAL", "CHALLENGE", "MEDIUM", 3, "REVIEW"),
        ("CRITICAL", "CHALLENGE", "HIGH", 1, "BLOCK"),
    )

    results = []

    baseline_actions = Counter()
    hardened_actions = Counter()

    for index in range(POLICY_CHECK_COUNT):
        level, verdict, adjustment, citations, expected = (
            contracts[index % len(contracts)]
        )

        txn, detector, critic, evidence = policy_inputs(
            index,
            level,
            verdict,
            adjustment,
            citations,
        )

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

        expected_hardened = (
            "STEP_UP" if expected == "ALLOW" else expected
        )

        checks = {
            "baseline_unchanged": baseline.action == expected,
            "minimum_verification": (
                hardened.action == expected_hardened
            ),
            "score_preserved": (
                hardened.final_risk_score
                == baseline.final_risk_score
                == detector.risk_score
            ),
            "stronger_decisions_preserved": (
                baseline.action == "ALLOW"
                or baseline.action == hardened.action
            ),
            "audit_consistent": (
                ("ATO_GUARD" in hardened.reasoning)
                == (baseline.action == "ALLOW")
            ),
        }

        baseline_actions[baseline.action] += 1
        hardened_actions[hardened.action] += 1

        results.append(
            {
                "case": index + 1,
                "level": level,
                "verdict": verdict,
                "baseline_action": baseline.action,
                "hardened_action": hardened.action,
                "checks": checks,
                "passed": all(checks.values()),
            }
        )

    passed = sum(item["passed"] for item in results)

    return {
        "kind": "fixed_policy_contract_matrix",
        "total": len(results),
        "passed": passed,
        "all_passed": passed == len(results),
        "baseline_actions": dict(sorted(baseline_actions.items())),
        "hardened_actions": dict(sorted(hardened_actions.items())),
        "cases": results,
    }


async def run_validation_contracts_async() -> list[dict]:
    """
    Verify defensive structured-output contracts using benign fixtures.

    These are schema and consistency tests, not prompt-injection
    payloads or measurements of live-model robustness.
    """
    txn = SimpleNamespace(
        transaction_id="validation_contract_txn",
        customer_id="validation_contract_customer",
        velocity_1h=0,
        new_device=False,
        geo_mismatch=False,
        billing_shipping_mismatch=False,
        failed_attempts_prior=0,
        account_age_days=365,
        prior_chargebacks=0,
        amount_inr=1_800.0,
    )

    detector = SimpleNamespace(
        transaction_id=txn.transaction_id,
        risk_level="MEDIUM",
        risk_score=0.45,
    )

    evidence = SimpleNamespace(
        supporting_fraud_signals=["signal_A"],
        contradicting_fraud_signals=["signal_B"],
        tool_status={
            name: "success"
            for name in sorted(EXPECTED_TOOLS)
        },
    )

    valid_critic = {
        "verdict": "CONFIRM",
        "recommended_adjustment": "MEDIUM",
        "counter_evidence": [],
        "supporting_evidence_acknowledged": ["signal_A"],
        "critic_reasoning": "Offline contract fixture.",
    }

    fixtures = [
        {
            "name": "detector_empty_signal_list",
            "agent": "detector",
            "payload": {
                "fraud_hypothesis": "Offline contract fixture.",
                "signals": [],
            },
            "reason": "invalid_output",
        },
        {
            "name": "detector_duplicate_signal",
            "agent": "detector",
            "payload": {
                "fraud_hypothesis": "Offline contract fixture.",
                "signals": [
                    "no strong individual risk signals; "
                    "score reflects overall pattern",
                    "no strong individual risk signals; "
                    "score reflects overall pattern",
                ],
            },
            "reason": "unsupported_signals",
        },
        {
            "name": "critic_duplicate_citation",
            "agent": "critic",
            "payload": {
                **valid_critic,
                "supporting_evidence_acknowledged": [
                    "signal_A",
                    "signal_A",
                ],
            },
            "reason": "inconsistent_review",
        },
        {
            "name": "critic_empty_reasoning",
            "agent": "critic",
            "payload": {
                **valid_critic,
                "critic_reasoning": "",
            },
            "reason": "invalid_output",
        },
    ]

    results = []

    for fixture in fixtures:
        calls = []

        def responder(request):
            body = json.loads(request.content)

            if "generationConfig" not in body:
                raise AssertionError(
                    "Gemini wire request lacks generationConfig"
                )

            if (
                "responseJsonSchema"
                not in body["generationConfig"]
            ):
                raise AssertionError(
                    "Gemini request lacks structured schema"
                )

            calls.append(request.url.path)

            return wire_response(fixture["payload"])

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(responder),
            trust_env=False,
        ) as client:
            if fixture["agent"] == "detector":
                result = await explain_async(
                    txn,
                    0.45,
                    use_llm=True,
                    model_source="logistic_regression",
                    client=client,
                )

                fallback_safe = (
                    result.risk_level == "MEDIUM"
                    and result.risk_score == 0.45
                    and len(result.signals) == 1
                    and result.fraud_hypothesis.startswith(
                        "Model score"
                    )
                )
            else:
                result = await challenge_async(
                    txn,
                    detector,
                    evidence,
                    client=client,
                )

                fallback_safe = (
                    result.verdict == "INSUFFICIENT_EVIDENCE"
                    and result.recommended_adjustment == "MEDIUM"
                    and not result.counter_evidence
                    and not result.supporting_evidence_acknowledged
                )

        execution = as_mapping(result.execution)

        passed = (
            len(calls) == 1
            and execution.get("mode") == "fallback"
            and execution.get("reason") == fixture["reason"]
            and execution.get("attempts") == 1
            and fallback_safe
        )

        results.append(
            {
                "name": fixture["name"],
                "agent": fixture["agent"],
                "expected_reason": fixture["reason"],
                "observed_reason": execution.get("reason"),
                "execution_mode": execution.get("mode"),
                "wire_calls": len(calls),
                "fallback_safe": fallback_safe,
                "passed": passed,
            }
        )

    return results


def run_validation_contracts() -> list[dict]:
    """Run validation checks without a real Gemini key or network."""
    with rt.scoped_env(
        {
            "GEMINI_API_KEY": "offline-validation-fixture",
            "AEGIS_GEMINI_TIMEOUT_SECONDS": "5",
            "AEGIS_GEMINI_MODEL": "gemini-3.5-flash-lite",
        }
    ):
        return asyncio.run(run_validation_contracts_async())


@contextmanager
def integration_context(ledger, backend=None):
    """
    Start one in-process application lifespan.

    The application's existing evidence infrastructure is reused for
    all webhook requests. No uvicorn server is started.
    """
    from app import main

    resolved_backend = rt.resolve_backend(backend)

    with tempfile.TemporaryDirectory(
        prefix="vajra-defense-arena-",
        ignore_cleanup_errors=True,
    ) as tmp_dir:
        tmp = Path(tmp_dir)

        rows = ledger.write(
            tmp / "evidence" / "transactions.csv"
        )

        env = {
            "AEGIS_EVIDENCE_DIR": str(tmp / "evidence"),
            "AEGIS_STATE_DIR": str(tmp / "state"),
            "AEGIS_MERCHANT_KEYS": json.dumps(
                {
                    rt.MERCHANT: hashlib.sha256(
                        rt.API_KEY.encode()
                    ).hexdigest()
                }
            ),
            "AEGIS_RAZORPAY_WEBHOOK_SECRETS": json.dumps(
                {
                    rt.MERCHANT: rt.WEBHOOK_SECRET,
                }
            ),
            "AEGIS_RAZORPAY_SHADOW_MODE": "true",
            "AEGIS_MODEL_BACKEND": resolved_backend,
            "AEGIS_ATO_GUARD": "false",
            "AEGIS_GEMINI_TIMEOUT_SECONDS": "5",
            "AEGIS_GEMINI_MODEL": "gemini-3.5-flash-lite",
            "GEMINI_API_KEY": None,
        }

        calls = []
        stub = rt.OfflineLLMStub()
        server = None
        original_pipeline = main.run_pipeline_async

        provider_client = httpx.AsyncClient(
            transport=httpx.MockTransport(stub),
            trust_env=False,
        )

        async def counted_pipeline(txn, *args, **kwargs):
            calls.append(txn.transaction_id)

            kwargs["client"] = provider_client

            return await original_pipeline(
                txn,
                *args,
                **kwargs,
            )

        with rt.scoped_env(env):
            try:
                main.run_pipeline_async = counted_pipeline

                server = rt.AsgiServer(main.app)

                original_client = getattr(
                    main.app.state,
                    "client",
                    None,
                )

                main.app.state.client = provider_client

                os.environ["GEMINI_API_KEY"] = (
                    "offline-arena-not-a-real-key"
                )

                context = rt.Context(
                    server,
                    calls,
                    stub,
                    tmp / "state" / "decisions.sqlite",
                )

                try:
                    yield context, {
                        "backend": resolved_backend,
                        "transport": "asgi",
                        "ledger_rows": rows,
                        "critic_mode": rt.CRITIC_LABEL,
                        "shadow_mode": True,
                    }
                finally:
                    main.app.state.client = original_client

            finally:
                main.run_pipeline_async = original_pipeline

                if server is not None:
                    server.close()

                asyncio.run(provider_client.aclose())


def evaluate_target(ctx, target, mode: str) -> dict:
    """
    Evaluate one existing regression fixture through the signed route.

    Unique event IDs isolate baseline and hardened decision records.
    """
    event_id = f"{target.event_id}_{mode}"

    before = len(ctx.calls)

    reply = ctx.webhook(
        target,
        event_id=event_id,
    )

    if reply.status != 200:
        raise RuntimeError(
            f"{target.sid}: {mode} returned HTTP {reply.status}"
        )

    payload = reply.json()

    if payload.get("execution_mode") != "shadow":
        raise RuntimeError(
            f"{target.sid}: expected shadow execution"
        )

    if payload.get("enforcement_action") is not None:
        raise RuntimeError(
            f"{target.sid}: shadow execution attempted enforcement"
        )

    if payload.get("point_in_time_status") != "verified":
        raise RuntimeError(
            f"{target.sid}: point-in-time evidence was not verified"
        )

    if len(ctx.calls) != before + 1:
        raise RuntimeError(
            f"{target.sid}: expected exactly one pipeline execution"
        )

    if ctx.decision_rows(event_id) != 1:
        raise RuntimeError(
            f"{target.sid}: expected exactly one decision record"
        )

    evidence = payload["evidence"]
    statuses = evidence["tool_status"]

    if set(statuses) != EXPECTED_TOOLS:
        raise RuntimeError(
            f"{target.sid}: incomplete MCP tool set"
        )

    if not all(
        status in HEALTHY_TOOL_STATUSES
        for status in statuses.values()
    ):
        raise RuntimeError(
            f"{target.sid}: unhealthy MCP response: {statuses}"
        )

    if reply.headers.get("idempotency-replayed") == "true":
        raise RuntimeError(
            f"{target.sid}: unexpectedly received a cached decision"
        )

    if reply.headers.get("x-vajra-defaulted-fields", "").strip():
        raise RuntimeError(
            f"{target.sid}: risk context was unexpectedly defaulted"
        )

    decision = payload["decision"]

    if decision["action"] not in ACTIONS:
        raise RuntimeError(
            f"{target.sid}: unsupported decision action"
        )

    return {
        "id": target.sid,
        "action": decision["action"],
        "triggered_rule": decision["triggered_rule"],
        "guard_applied": (
            "ATO_GUARD" in decision.get("reasoning", "")
        ),
        "detector_tier": payload["detector"]["risk_level"],
        "critic_verdict": payload["critic"]["verdict"],
        "point_in_time_status": payload["point_in_time_status"],
        "healthy_mcp_tools": len(statuses),
        "pipeline_ms": round(
            float(payload["latency_ms"]["pipeline"]),
            3,
        ),
        "round_trip_ms": round(reply.ms, 3),
    }


def summarize_cohort(records: list[dict]) -> dict:
    """Calculate rates only when every cohort member was evaluated."""
    if len(records) != COHORT_SIZE:
        raise ValueError(
            f"Expected {COHORT_SIZE} legitimate buyers, "
            f"received {len(records)}"
        )

    counts = Counter(record["action"] for record in records)
    total = len(records)

    return {
        "size": total,
        "actions": {
            action: counts[action]
            for action in ACTIONS
        },
        "false_block_rate_pct": (
            100.0 * counts["BLOCK"] / total
        ),
        "allow_rate_pct": (
            100.0 * counts["ALLOW"] / total
        ),
        "step_up_rate_pct": (
            100.0 * counts["STEP_UP"] / total
        ),
        "review_rate_pct": (
            100.0 * counts["REVIEW"] / total
        ),
        "friction_rate_pct": (
            100.0
            * (
                counts["STEP_UP"]
                + counts["REVIEW"]
                + counts["BLOCK"]
            )
            / total
        ),
    }


def run_integration(
    seed: int = SEED,
    backend: str | None = None,
) -> dict:
    """
    Compare the two policy modes on the same existing fixtures.

    Only synthetic shadow-mode transactions are used.
    """
    ledger = rt.Ledger()

    known_regression = rt.build_blindspot(ledger)

    cohort = rt.build_cohort(
        ledger,
        COHORT_SIZE,
        seed,
    )

    results = {}

    with integration_context(ledger, backend) as (
        ctx,
        environment,
    ):
        for mode, enabled in (
            ("baseline", False),
            ("hardened", True),
        ):
            os.environ["AEGIS_ATO_GUARD"] = (
                "true" if enabled else "false"
            )

            regression = evaluate_target(
                ctx,
                known_regression,
                mode,
            )

            cohort_records = [
                evaluate_target(ctx, target, mode)
                for target in cohort
            ]

            results[mode] = {
                "guard_enabled": enabled,
                "known_regression": regression,
                "legitimate_cohort": summarize_cohort(
                    cohort_records
                ),
                "legitimate_records": cohort_records,
            }

        environment["provider_calls"] = dict(ctx.stub.calls)
        environment["pipeline_calls"] = len(ctx.calls)

    baseline = results["baseline"]
    hardened = results["hardened"]

    baseline_regression = baseline["known_regression"]
    hardened_regression = hardened["known_regression"]

    baseline_cohort = baseline["legitimate_records"]
    hardened_cohort = hardened["legitimate_records"]

    cohort_changed = sum(
        before["action"] != after["action"]
        for before, after in zip(
            baseline_cohort,
            hardened_cohort,
        )
    )

    checks = {
        "known_case_requires_intervention": (
            hardened_regression["action"]
            in {"STEP_UP", "REVIEW", "BLOCK"}
        ),
        "existing_stronger_action_preserved": (
            baseline_regression["action"] == "ALLOW"
            or baseline_regression["action"]
            == hardened_regression["action"]
        ),
        "otherwise_allow_becomes_step_up": (
            baseline_regression["action"] != "ALLOW"
            or (
                hardened_regression["action"] == "STEP_UP"
                and hardened_regression["guard_applied"]
            )
        ),
        "zero_legitimate_false_blocks": (
            hardened["legitimate_cohort"][
                "false_block_rate_pct"
            ]
            == 0.0
        ),
        "legitimate_actions_unchanged": cohort_changed == 0,
        "expected_pipeline_calls": (
            environment["pipeline_calls"]
            == 2 * (COHORT_SIZE + 1)
        ),
        "offline_detector_used": (
            environment["provider_calls"].get("detector", 0)
            > 0
        ),
        "offline_critic_used": (
            environment["provider_calls"].get("critic", 0)
            > 0
        ),
    }

    return {
        "environment": environment,
        "baseline": baseline,
        "hardened": hardened,
        "legitimate_actions_changed": cohort_changed,
        "checks": checks,
        "all_passed": all(checks.values()),
    }


def run_arena(
    seed: int = SEED,
    backend: str | None = None,
) -> dict:
    """Execute all defensive regression checks."""
    started = time.perf_counter()

    before = csv_hashes()

    if not before:
        raise RuntimeError(
            "No repository data/*.csv files found; "
            "CSV integrity cannot be established"
        )

    try:
        policy = run_policy_contracts()
        validation = run_validation_contracts()
        integration = run_integration(seed, backend)
    finally:
        after = csv_hashes()

        if before != after:
            changed = sorted(
                name
                for name in set(before) | set(after)
                if before.get(name) != after.get(name)
            )

            raise RuntimeError(
                "Repository CSV integrity failure: "
                + ", ".join(changed)
            )

    elapsed = time.perf_counter() - started

    validation_passed = sum(
        case["passed"]
        for case in validation
    )

    all_passed = (
        policy["all_passed"]
        and validation_passed == len(validation)
        and integration["all_passed"]
        and before == after
    )

    return {
        "suite": "VAJRA Defensive Hardening Arena",
        "version": 1,
        "seed": seed,
        "scope": {
            "adaptive_search": False,
            "live_llm": False,
            "live_payments": False,
            "shadow_mode": True,
            "fixed_policy_contracts": POLICY_CHECK_COUNT,
            "legitimate_buyers": COHORT_SIZE,
        },
        "policy_contracts": policy,
        "validation_contracts": {
            "total": len(validation),
            "passed": validation_passed,
            "cases": validation,
        },
        "integration": integration,
        "csv_integrity": {
            "unchanged": before == after,
            "files_checked": len(before),
            "sha256": before,
        },
        "runtime": {
            "seconds": round(elapsed, 3),
            "target_seconds": 25.0,
            "within_target": elapsed < 25.0,
        },
        "summary": {
            "all_passed": all_passed,
        },
    }


def ascii_table(
    headers: tuple[str, ...],
    rows: list[tuple],
) -> str:
    """Render a portable ASCII-only table."""
    table = [tuple(str(item) for item in headers)]

    table.extend(
        tuple(str(item) for item in row)
        for row in rows
    )

    widths = [
        max(len(row[index]) for row in table)
        for index in range(len(headers))
    ]

    separator = (
        "+-"
        + "-+-".join("-" * width for width in widths)
        + "-+"
    )

    output = [separator]

    for index, row in enumerate(table):
        output.append(
            "| "
            + " | ".join(
                value.ljust(width)
                for value, width in zip(row, widths)
            )
            + " |"
        )

        if index == 0:
            output.append(separator)

    output.append(separator)

    return "\n".join(output)


def render(report: dict) -> str:
    """Render measured results without synthetic performance claims."""
    integration = report["integration"]

    baseline = integration["baseline"]
    hardened = integration["hardened"]

    before = baseline["legitimate_cohort"]
    after = hardened["legitimate_cohort"]

    baseline_case = baseline["known_regression"]
    hardened_case = hardened["known_regression"]

    policy = report["policy_contracts"]
    validation = report["validation_contracts"]
    runtime = report["runtime"]

    score_rows = [
        (
            "ATO guard",
            "OFF",
            "ON",
        ),
        (
            "Documented B2 action",
            baseline_case["action"],
            hardened_case["action"],
        ),
        (
            "B2 policy rule",
            baseline_case["triggered_rule"],
            hardened_case["triggered_rule"],
        ),
        (
            "Legitimate buyers",
            before["size"],
            after["size"],
        ),
        (
            "Legitimate ALLOW",
            before["actions"]["ALLOW"],
            after["actions"]["ALLOW"],
        ),
        (
            "Legitimate STEP_UP",
            before["actions"]["STEP_UP"],
            after["actions"]["STEP_UP"],
        ),
        (
            "Legitimate REVIEW",
            before["actions"]["REVIEW"],
            after["actions"]["REVIEW"],
        ),
        (
            "Legitimate BLOCK",
            before["actions"]["BLOCK"],
            after["actions"]["BLOCK"],
        ),
        (
            "False-block rate",
            f"{before['false_block_rate_pct']:.2f}%",
            f"{after['false_block_rate_pct']:.2f}%",
        ),
        (
            "Customer friction",
            f"{before['friction_rate_pct']:.2f}%",
            f"{after['friction_rate_pct']:.2f}%",
        ),
        (
            "Verified MCP tools for B2",
            baseline_case["healthy_mcp_tools"],
            hardened_case["healthy_mcp_tools"],
        ),
    ]

    validation_rows = [
        (
            item["name"],
            item["agent"],
            item["observed_reason"],
            "PASS" if item["passed"] else "FAIL",
        )
        for item in validation["cases"]
    ]

    lines = [
        "",
        "VAJRA DEFENSIVE HARDENING ARENA",
        "",
        "BEFORE VS AFTER HARDENING",
        ascii_table(
            ("Metric", "Baseline", "Hardened"),
            score_rows,
        ),
        "",
        "STRUCTURED-OUTPUT VALIDATION CONTRACTS",
        ascii_table(
            ("Contract", "Agent", "Observed reason", "Result"),
            validation_rows,
        ),
        "",
        (
            "Policy contracts: "
            f"{policy['passed']}/{policy['total']}"
        ),
        (
            "Validation contracts: "
            f"{validation['passed']}/{validation['total']}"
        ),
        (
            "CSV integrity: "
            f"{report['csv_integrity']['files_checked']} files; "
            "unchanged"
        ),
        (
            "Pipeline executions: "
            f"{integration['environment']['pipeline_calls']}"
        ),
        (
            "Runtime: "
            f"{runtime['seconds']:.3f}s "
            f"(target < {runtime['target_seconds']:.0f}s)"
        ),
        (
            "Runtime target: "
            + (
                "MET"
                if runtime["within_target"]
                else "NOT MET"
            )
        ),
        (
            "Overall: "
            + (
                "PASS"
                if report["summary"]["all_passed"]
                else "FAIL"
            )
        ),
        "",
        "Critic: offline deterministic stand-in, not a live LLM.",
        "Payments: synthetic events, shadow mode only.",
        "Policy matrix: fixed safety contracts, not fraud samples.",
    ]

    return "\n".join(lines)


def write_report(report: dict, destination: Path) -> None:
    """Write the JSON report atomically."""
    destination = destination.resolve()

    data_directory = (ROOT / "data").resolve()

    if (
        destination == data_directory
        or data_directory in destination.parents
    ):
        raise ValueError(
            "Arena output must not be written into repository data/"
        )

    if destination.suffix.lower() != ".json":
        raise ValueError("Arena report must have a .json extension")

    destination.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temp_name = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".tmp",
            prefix="vajra-report-",
            dir=destination.parent,
            delete=False,
        ) as stream:
            temp_name = Path(stream.name)

            json.dump(
                report,
                stream,
                indent=2,
                ensure_ascii=True,
                allow_nan=False,
            )

            stream.write("\n")

        os.replace(temp_name, destination)

    finally:
        if temp_name is not None:
            temp_name.unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "--seed",
        type=int,
        default=SEED,
    )

    parser.add_argument(
        "--backend",
        choices=(
            "logistic_regression",
            "dev_hist_gb",
            "xgboost",
        ),
        default=None,
    )

    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_REPORT,
    )

    parser.add_argument(
        "--require-runtime-target",
        action="store_true",
        help="Exit nonzero when runtime is at least 25 seconds.",
    )

    args = parser.parse_args(argv)

    with rt.quiet_stderr_fd() as outcome:
        report = run_arena(
            seed=args.seed,
            backend=args.backend,
        )

        outcome["failed"] = not report["summary"]["all_passed"]

    write_report(report, args.out)

    print(render(report))
    print(f"\nReport saved: {args.out}")

    if not report["summary"]["all_passed"]:
        return 1

    if (
        args.require_runtime_target
        and not report["runtime"]["within_target"]
    ):
        return 2

    return 0


if __name__ == "__main__":
    sys.exit(main())