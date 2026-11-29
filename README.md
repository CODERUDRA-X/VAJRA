<div align="center">

<img src="assets/vajra-banner.svg" alt="VAJRA — Evidence-Gated Payment Defense" width="100%"/>

<br/>

![Tests](https://img.shields.io/badge/backend_tests-40_passing-22D3EE?style=for-the-badge&labelColor=0D1426)
![Brier](https://img.shields.io/badge/Brier_skill-%2B26.29%25-8B5CF6?style=for-the-badge&labelColor=0D1426)
![Mode](https://img.shields.io/badge/default_mode-shadow-34D399?style=for-the-badge&labelColor=0D1426)
![Evidence](https://img.shields.io/badge/evidence-synthetic-FBBF24?style=for-the-badge&labelColor=0D1426)
[![Inspired by AEGIS-SWARM](https://img.shields.io/badge/inspired_by-AEGIS--SWARM-8B5CF6?style=for-the-badge&labelColor=0D1426)](https://github.com/CODERUDRA-X/AEGIS-SWARM)

![Python](https://img.shields.io/badge/Python-3.12-3B82F6?style=flat-square&logo=python&logoColor=white&labelColor=0D1426)
![FastAPI](https://img.shields.io/badge/FastAPI-API-22D3EE?style=flat-square&logo=fastapi&logoColor=white&labelColor=0D1426)
![Next.js](https://img.shields.io/badge/Next.js-16-white?style=flat-square&logo=nextdotjs&logoColor=white&labelColor=0D1426)
![MCP](https://img.shields.io/badge/MCP-stdio_pool-8B5CF6?style=flat-square&labelColor=0D1426)
![Gemini](https://img.shields.io/badge/Gemini-optional-3B82F6?style=flat-square&logo=googlegemini&logoColor=white&labelColor=0D1426)

**[Lineage](#-born-from-aegis-swarm)** · **[Architecture](#-architecture)** · **[Decision ladder](#-the-decision-ladder)** · **[Results](#-measured-results)** · **[Quick start](#-quick-start)** · **[Merchant API](#-integrate-a-merchant)** · **[Trust boundary](#-trust-boundary)**

</div>

<img src="assets/divider.svg" alt="" width="100%"/>

## ⚡ What is VAJRA?

VAJRA evaluates a payment, retrieves the evidence **available at that payment's event time**, challenges its own first assessment, and returns an **auditable policy decision**. Every recommendation carries the model score, evidence status, critic review, triggered rule and execution timings.

> **The principle:** models may *explain* and *challenge*. They never *decide*. A deterministic policy gate owns the final action, so identical validated inputs always route identically.

It is built for engineers exploring fraud controls **alongside** existing checkout systems: merchant authentication, durable retry handling and **shadow-first** evaluation are included. An operations console makes each decision inspectable, and an evaluation harness measures fraud ranking, calibration, payment friction and modeled monetary loss.

<img src="assets/stats.svg" alt="Key numbers" width="100%"/>

## 🧬 Born from AEGIS-SWARM

VAJRA is the **fintech sibling of [AEGIS-SWARM](https://github.com/CODERUDRA-X/AEGIS-SWARM)**, my consensus-driven multi-agent crowd safety system. AEGIS-SWARM runs a Scout → Risk → Critic → Commander pipeline over MCP tools, with Pydantic `Literal` schemas to stop hallucinated threat tiers. VAJRA takes those lessons and re-applies them to **payment risk**: sense, score, challenge, then let a deterministic authority decide.

<img src="assets/lineage.svg" alt="AEGIS-SWARM to VAJRA lineage" width="100%"/>

What changed on purpose: a calibrated classifier replaces a heuristic risk agent, evidence is **event-time safe**, retries are idempotent per merchant, and the final authority is a **deterministic gate** rather than an agent. VAJRA has its own evaluation scope and makes no claim to share code or results with its predecessor.

## 🧭 Why it is different

| | Typical fraud demo | VAJRA |
|---|---|---|
| **Who decides?** | Model or LLM output, directly | Deterministic gate (R1–R9), closed action type |
| **History leakage** | Rolling averages quietly include the future | Strictly-before-cutoff spend; undated history reports *unavailable* |
| **Scores** | Raw classifier output | Validation-fit calibrated probability, raw score kept alongside |
| **Retries** | Double evaluation, double side effects | Per-merchant idempotency, byte-identical replay |
| **LLM failure** | Pipeline breaks or hallucinates | Bounded async calls, audited fallbacks |
| **Claims** | "99% accurate" | Every limit is written down: see [Trust boundary](#-trust-boundary) |

<img src="assets/divider.svg" alt="" width="100%"/>

## 🏗 Architecture

<img src="assets/architecture.svg" alt="VAJRA architecture" width="100%"/>

A classifier produces the probability, the detector explains it, the investigator retrieves evidence through a persistent MCP stdio pool, and the critic reviews the assessment. The policy gate owns the final action.

| Component | Responsibility | Implementation |
|---|---|---|
| 🧮 **Baseline** | Train preprocessing and classifier, then calibrate on a separate validation split | [baseline.py](app/models/baseline.py) |
| 🔎 **Detector** | Explain the model score with constrained signal references | [detector.py](app/agents/detector.py) |
| 🕵️ **Investigator** | Retrieve evidence, identify supporting and contradicting signals | [investigator.py](app/agents/investigator.py) |
| ⚔️ **Critic** | Challenge or confirm with validated evidence citations | [critic.py](app/agents/critic.py) |
| 🛡 **Policy gate** | Apply R1–R9 and emit a closed action type | [gate.py](app/policy/gate.py) |
| 🔐 **Merchant boundary** | Authenticate tenants and replay committed decisions | [merchant.py](app/services/merchant.py) |
| 🖥 **Console** | Inspect fixtures, change amounts, examine evidence and timings | [page.tsx](frontend/app/page.tsx) |

<details>
<summary><b>Prefer text? Mermaid version of the same flow</b></summary>

```mermaid
flowchart TD
    Request["Merchant transaction"] --> Auth["API key and request validation"]
    Auth --> Retry{"Cached decision?"}
    Retry -->|Yes| Replay["Replay original response bytes"]
    Retry -->|No| Score["Classifier and validation-fit calibration"]
    Score --> Detector["Detector explanation"]
    Detector --> Investigator["Investigator"]
    Investigator --> Pool["Persistent MCP stdio pool"]
    Pool --> Tools["Customer, device, velocity and history tools"]
    Tools --> Evidence["Evidence with source statuses"]
    Evidence --> Critic["Critic review"]
    Critic --> Gate["Deterministic policy gate"]
    Gate --> Action["ALLOW · STEP_UP · REVIEW · BLOCK"]
    Action --> Audit["Store response and return audit"]
```
</details>

Gemini explanations and reviews use bounded asynchronous requests with audited fallbacks. Provider-generated reviews can still vary between fresh evaluations; the gate's routing for identical validated inputs does not.

## 🪜 The decision ladder

| Action | Meaning | Who acts |
|:---:|---|---|
| 🟢 **ALLOW** | Evidence and score support proceeding | Caller |
| 🔵 **STEP_UP** | Add friction (for example, authenticate again) | Caller |
| 🟡 **REVIEW** | Route to a human or queue | Caller |
| 🔴 **BLOCK** | Hard block recommendation | Caller |

> [!NOTE]
> VAJRA **recommends**. In shadow mode (the default) `enforcement_action` is `null`. With `shadow_mode: false` it carries the gate recommendation, and gateway charges, block instructions and REVIEW callbacks remain the caller's job.

<img src="assets/divider.svg" alt="" width="100%"/>

## 🔬 Engineering evidence

| Property | Implementation and observed verification |
|---|---|
| ⏱ **Event-time evidence** | Historical spending uses timestamps strictly before the payment cutoff. Undated history reports its unavailable status. |
| ♻️ **MCP recovery** | Lifespan-managed sessions reuse subprocesses. Tests terminate a child during retrieval and verify replacement. |
| 🔁 **Retry consistency** | Eight simultaneous identical merchant requests invoked one pipeline and received byte-identical bodies. |
| 🧵 **Worker coordination** | Two independent processes sharing the local ledger computed one response for the same merchant key. |
| 🏢 **Tenant isolation** | Evidence identifiers are namespaced. A dated snapshot was visible only to its owning tenant. |
| 📐 **Contract parity** | TypeScript request, response and portfolio types are generated from Pydantic schemas. |
| ✅ **Verification** | 40 passing backend tests, a passing Next.js build, lint and TypeScript checks, and browser interactions against FastAPI. |

These results describe the verified release. The [commands below](#-verify-or-reproduce) reproduce the checks for later changes. Full write-up: [Verification report](FINAL_VERIFICATION_REPORT.md).

<img src="assets/divider.svg" alt="" width="100%"/>

## 📊 Measured results

<img src="assets/data-split.svg" alt="Train, validation, test split" width="100%"/>

The reference experiment uses 900 synthetic payments with a fixed 630/135/135 split, logistic regression, real MCP stdio and deterministic agents. The test partition has 20 fraud and 115 legitimate payments.

### Calibration

<img src="assets/calibration.svg" alt="Calibration results" width="100%"/>

The classifier and preprocessing fit 630 training rows. A regularized sigmoid fit raw log odds against labels on 135 separate validation rows. The holdout was used for paired measurement only. **Ranking (AP 0.5652, ROC-AUC 0.7435) is identical before and after**; calibration fixes probability quality, and the fixed gate cutoffs then intervene less.

### Routing

<img src="assets/decisions.svg" alt="Decision distribution" width="100%"/>

### Latency

<img src="assets/latency.svg" alt="Stage latency" width="100%"/>

### Full comparison

<details>
<summary><b>Every measurement across the three audited stages</b></summary>

| Measurement | Backend hardening | Metrics expansion | Calibrated release |
|---|---:|---:|---:|
| Passing backend tests | 32 | 36 | 40 |
| Synthetic train / validation / test | 630 / 135 / 135 | same | same |
| Held-out ALLOW / STEP_UP / REVIEW / BLOCK | 92 / 29 / 4 / 10 | same | 127 / 3 / 0 / 5 |
| Fraud hard-blocked, of 20 | 8 | 8 | 5 |
| Legitimate hard-blocked, of 115 | 2 | 2 | 0 |
| Fixed-cost policy / binary comparator, INR | 82,930 / 109,000 | same | 130,150 / 140,500 |
| Average precision / ROC-AUC | — | 0.56524 / 0.74348 | 0.56524 / 0.74348 |
| Brier / training-prevalence reference | — | 0.15748 / 0.12621 | 0.09303 / 0.12621 |
| Legitimate GMV hard-blocked | — | ₹4,079.80 | ₹0 |
| Legitimate R4 GMV challenged instead of blocked | — | ₹17,835.47 | ₹0 |
| Amount-weighted modeled loss saved vs contemporaneous binary comparator | — | +₹7,733.91 | −₹11,604.56 |
| Sequential pipeline p50 / p95 / p99, ms | — | 9.69 / 12.91 / 21.56 | 10.65 / 15.06 / 18.10 |
</details>

> [!WARNING]
> **Read this before quoting any number.** Under the amount-weighted scenario the calibrated gate carries ₹58,565.33 expected loss against ₹46,960.77 for its binary comparator, so the calibrated policy **does not** beat that comparator there. Hard-block recall fell from 40% to 25% with fixed cutoffs. The fixed-cost simulation uses different assumptions, and neither scenario measures collected revenue. Of 135 test transactions, 122 belong to customers also present in training. The scores are better *calibrated*, not proven more *profitable*. The right first engagement is shadow evaluation with mature labels.

<details>
<summary><b>Audit history and public benchmark</b></summary>

- The first audit found that 61 of 135 test-row history averages incorporated another held-out row. Undated ledgers now report unavailable cross-event history.
- In an earlier hardening round, eight concurrent requests shared two real MCP children, and a killed child was replaced during the affected request.
- In the final merchant test, eight concurrent identical requests invoked one pipeline, and independent tenants using the same key received separate decisions.
- A 500-row public ULB-format sample used a chronological 350/75/75 split with 8/1/1 frauds. The single test fraud ranked first and went to REVIEW (sample AP and ROC-AUC 1.0, Brier 0.00001000). That benchmark has its own native-feature model and sparse evidence; its full-data and live-Gemini outcomes remain unknown. See the [public benchmark output](evaluation_results/ulb_sample/report.json).
</details>

<img src="assets/divider.svg" alt="" width="100%"/>

## 🚀 Quick start

Use **Python 3.12** and **Node 22+**. Run commands from the repository root in Linux, macOS or WSL. The merchant retry ledger uses Linux file locks, so WSL or a Linux container is the supported path for merchant API testing on Windows. Leave merchant credentials unset for the public fixture console.

> [!NOTE]
> The implementation keeps the `AEGIS_*` configuration prefix and some historical schema identifiers. Use the variable names exactly as shown.

**1 · API**

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
export AEGIS_MODEL_BACKEND=logistic_regression OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m uvicorn app.main:app --port 8000
```

**2 · Console** (second terminal, then open http://localhost:3000)

```bash
cd frontend
npm ci
npm run build
npm start -- -H 127.0.0.1
```

The slider changes the scored request. The inspector shows real tool statuses, agent modes, calibrated and raw probabilities, the decision rule and timings. The portfolio panel uses the shipped synthetic replay independently of the selected case.

<details>
<summary><b>Remote demo and deployment notes</b></summary>

Set `NEXT_PUBLIC_API_URL` at frontend build time and `FRONTEND_URL` on the API. The production Docker target runs the API and its MCP children; deploy the Next application separately. A configured merchant service disables both anonymous analysis routes, so use a separate fixture deployment for the public console.
</details>

## 🔌 Integrate a merchant

`POST /v1/evaluate-transaction` accepts the transaction and an optional `shadow_mode` boolean (default `true`). Full request: [examples/evaluate.json](examples/evaluate.json).

| Contract | Behavior |
|---|---|
| `X-API-Key` | Identifies the merchant via a configured token digest |
| `Idempotency-Key` | Identifies one logical evaluation within that merchant |
| `shadow_mode: true` | Returns the recommendation with `enforcement_action: null` |
| `shadow_mode: false` | Returns the gate recommendation in `enforcement_action` for the caller to act on |
| Same key, different request | HTTP **409** |
| Missing credentials / invalid input | **401** / **422** |
| Evidence service unavailable or busy | Retryable error (**503**) |

Responses include `transaction`, `detector`, `evidence`, `critic`, `decision`, `execution_mode`, `enforcement_action`, `as_of`, `point_in_time_status`, `calibration`, `latency_ms` and `evaluated_gmv_inr`. The schema lives in [merchant.py](app/schemas/merchant.py); start the API and open `/docs` for OpenAPI.

<details open>
<summary><b>Run a local merchant instance and prove replay (port 8090)</b></summary>

Production callers should use HTTPS. Generate the token once and provision it through your secret manager; the service configuration holds only its digest. Rotating a token under the same merchant ID preserves its retry ledger.

```bash
export AEGIS_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export AEGIS_MERCHANT_KEYS="$(python -c 'import hashlib,json,os; print(json.dumps({"pilot": hashlib.sha256(os.environ["AEGIS_API_KEY"].encode()).hexdigest()}))')"
export AEGIS_STATE_DIR="$PWD/.aegis-state"
export AEGIS_MODEL_BACKEND=logistic_regression OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m uvicorn app.main:app --port 8090 &
merchant_pid=$!
until curl -fsS http://localhost:8090/api/health >/dev/null; do sleep 1; done
for attempt in 1 2; do
  curl --fail-with-body -sS -D "headers-$attempt.txt" -o "decision-$attempt.json" \
    -H "Content-Type: application/json" -H "X-API-Key: $AEGIS_API_KEY" \
    -H "Idempotency-Key: checkout-101" --data-binary @examples/evaluate.json \
    http://localhost:8090/v1/evaluate-transaction
done
cmp decision-1.json decision-2.json
cat headers-2.txt
kill "$merchant_pid"
```

`cmp` printing nothing means both responses are byte-identical. Check the `Idempotency-Replayed` header on the second call.
</details>

<details>
<summary><b>Idempotency and retry semantics</b></summary>

Use a unique key per logical evaluation and retain it for retries. Repeating a completed request replays its original response bytes, including timing fields. A crash before commit can repeat an unfinished evaluation. Single-host workers coordinate with local file locks and SQLite. Mount `AEGIS_STATE_DIR` on persistent local storage writable by the service UID. Decisions persist until the operator removes them, so size, restrict, back up and expire the store according to the merchant's contracted retention period. Independent replicas need shared transactional coordination before retries can be routed across hosts.
</details>

<details>
<summary><b>Bring your own evidence (pilot setup)</b></summary>

The shipped CSVs contain synthetic evidence. For a pilot, point `AEGIS_EVIDENCE_DIR` to a private directory containing `transactions.csv`. Match the shipped columns for amounts and prior-state fields, supply offset-aware timestamps, and use `app.services.merchant.scoped_id(merchant, original_id)` for both identifiers in each ledger row. Store only authorization-time snapshots. The main model still trains on the shipped dataset. Restart workers after replacing the snapshot. Without a matching record, tools report missing evidence and the result reports partial coverage. Rows at the exact cutoff are excluded from historical spend. Only use enabled Gemini calls for merchant data under an approved provider arrangement.
</details>

<img src="assets/divider.svg" alt="" width="100%"/>

## 🧾 Trust boundary

<img src="assets/trust-boundary.svg" alt="Verified versus not claimed" width="100%"/>

Prospective multi-merchant evaluation, review-resolution callback delivery and horizontal database coordination remain outside the implemented release. A Docker engine and live Gemini credentials were unavailable during release verification.

## 🔁 Verify or reproduce

```bash
python -m pytest -q tests
python scripts/generate_console_types.py --check
python -m app.services.evaluation logistic_regression
python scripts/benchmark_ieee_cis_or_creditcard.py --download sample --out evaluation_results/public_replay
(cd frontend && npm ci && npm run lint && npm run build && npx --no-install tsc --noEmit)
docker build --target test -t aegis-test .
docker build --target production -t aegis-api .
```

The evaluation JSON includes reliability bins, confusion matrices, both PR-area definitions, GMV attribution, loss assumptions and stage-wise latency percentiles. The CSV holds all 135 decisions. Docker commands are reproduction instructions.

- 📄 [Evaluation and cost scenarios](evaluation_results/evaluation_report.json)
- 🧾 [Per-payment audit](evaluation_results/per_transaction_results.csv)
- 🛡 [Deterministic policy rules](app/policy/gate.py)
- 💼 [Integration pitch, demo and outreach](MONETIZATION_AND_OUTREACH_KIT.md)

## 🗺 Roadmap

- [x] Calibrated scoring with held-out validation
- [x] Event-time evidence, MCP recovery, tenant isolation
- [x] Merchant auth, durable idempotency, shadow mode
- [x] Generated frontend contracts and browser-verified console
- [ ] Prospective, time-separated multi-merchant evaluation with mature labels
- [ ] Review-resolution callback delivery
- [ ] Horizontal database coordination for multi-host retries
- [ ] Live payment processor and Gemini certification

## 📁 Repository guide

| Path | Contents |
|---|---|
| `app/agents/` | Detector, investigator, critic and provider timeout handling |
| `app/mcp/` | Stdio transport, persistent sessions, indexed evidence tools |
| `app/policy/` | Deterministic action rules |
| `app/models/` · `app/services/` | Training, calibration, orchestration, merchant handling, evaluation |
| `app/schemas/` | Validated transaction and audit contracts |
| `frontend/` | Next.js operations console |
| `data/` | Synthetic training and demo fixtures |
| `evaluation_results/` | Machine-readable metrics and per-transaction results |
| `scripts/` | Public-data adapter, Gemini diagnostic, contract generator, README asset builder |
| `tests/` | Pipeline, transport, metric and merchant regression checks |
| `assets/` | README visuals: SVG sources and 2x PNG exports |

<img src="assets/divider.svg" alt="" width="100%"/>

<div align="center">

<img src="assets/vajra-logo.svg" alt="VAJRA logo" width="84"/>

**Created by [Shreyansh Srivastava](https://github.com/CODERUDRA-X) · CODERUDRA-X**

Inspired by [AEGIS-SWARM](https://github.com/CODERUDRA-X/AEGIS-SWARM), VAJRA is its fintech counterpart: the same multi-agent, evidence-first philosophy applied to payment-risk investigation, adversarial review and policy enforcement. It has its own product identity and evaluation scope.

<sub>Assets regenerate with <code>python scripts/build_readme_assets.py</code></sub>

</div>
