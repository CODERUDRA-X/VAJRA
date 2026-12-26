<div align="center">

<img src="assets/vajra-banner.svg" alt="VAJRA: evidence-gated payment defense" width="100%"/>

<br/>

![Tests](https://img.shields.io/badge/tests-331_passing-22D3EE?style=for-the-badge&labelColor=0D1426)
![Webhook](https://img.shields.io/badge/signed_webhook-8%2F8_checks-34D399?style=for-the-badge&labelColor=0D1426)
![PR-AUC](https://img.shields.io/badge/ULB_PR--AUC-0.752-8B5CF6?style=for-the-badge&labelColor=0D1426)
![Mode](https://img.shields.io/badge/default_mode-shadow-34D399?style=for-the-badge&labelColor=0D1426)
![Data](https://img.shields.io/badge/evidence-synthetic_%2B_ULB-FBBF24?style=for-the-badge&labelColor=0D1426)
[![Inspired by AEGIS-SWARM](https://img.shields.io/badge/inspired_by-AEGIS--SWARM-8B5CF6?style=for-the-badge&labelColor=0D1426)](https://github.com/CODERUDRA-X/AEGIS-SWARM)

![Python](https://img.shields.io/badge/Python-3.12-3B82F6?style=flat-square&logo=python&logoColor=white&labelColor=0D1426)
![FastAPI](https://img.shields.io/badge/FastAPI-API-22D3EE?style=flat-square&logo=fastapi&logoColor=white&labelColor=0D1426)
![Next.js](https://img.shields.io/badge/Next.js-16-white?style=flat-square&logo=nextdotjs&logoColor=white&labelColor=0D1426)
![MCP](https://img.shields.io/badge/MCP-stdio_pool-8B5CF6?style=flat-square&labelColor=0D1426)
![Razorpay](https://img.shields.io/badge/Razorpay-signed_webhooks-3B82F6?style=flat-square&labelColor=0D1426)
![Gemini](https://img.shields.io/badge/Gemini-optional-3B82F6?style=flat-square&logo=googlegemini&logoColor=white&labelColor=0D1426)

**[In plain words](#-in-plain-words)** · **[Lineage](#-born-from-aegis-swarm)** · **[Architecture](#-architecture)** · **[Webhook](#-signed-razorpay-webhook)** · **[Results](#-measured-results)** · **[Red team](#%EF%B8%8F-adversarial-testing)** · **[Trade-offs](#%EF%B8%8F-design-trade-offs)** · **[Quick start](#-quick-start)** · **[Trust boundary](#-trust-boundary)**

</div>

<img src="assets/divider.svg" alt="" width="100%"/>

## ⚡ What is VAJRA?

VAJRA is a deterministic, evidence-gated payment risk engine. Models score, agents investigate, a critic challenges, and fixed rules (R1–R9) own the final action, so identical validated inputs always route identically.

It runs **beside** an existing checkout. It takes a signed Razorpay webhook or an API call and returns one of four recommendations, with the score, evidence, rule and timings that produced it. Shadow mode is the default, so a pilot observes traffic without blocking it.

<img src="assets/stats.svg" alt="331 tests, 8 of 8 webhook checks, ULB PR-AUC 0.752, 0 of 115 legitimate payments blocked" width="100%"/>

<div align="center">
<img src="assets/webhook-demo.gif" alt="Eight signed webhook checks passing: allow, step up, replay, 409 and 401" width="100%"/>
<sub>Replay of a real local run (<a href="assets/webhook-run.txt">raw output</a>).</sub>
</div>

<img src="assets/divider.svg" alt="" width="100%"/>

## 📦 What it is, and what it is not
 
VAJRA is a **backend payment-risk decision API with a webhook sidecar**. Think of ABS in a car: the driver never opens an ABS app; it works behind the pedal.
 
| Is VAJRA... | Answer |
|---|---|
| A backend API and webhook service? | **Yes.** This is the product |
| A multi-stage agent pipeline? | **Yes, inside.** Fixed rules still make the decision |
| A web console? | **Yes, for operators**, not for shoppers |
| A new LLM? | No. A small calibrated classifier scores; Gemini is optional |
| A mobile or desktop app? | No |
 
### Two ways to plug it in
 
```mermaid
flowchart TB
    subgraph A["A. Shadow sidecar: observe"]
        direction LR
        P1["Payment authorized"] --> W["Razorpay webhook"] --> V1["VAJRA"] --> L["Recommendation recorded"]
    end
    subgraph B["B. Inline API: act before charging"]
        direction LR
        C["Checkout backend"] --> V2["VAJRA"] --> D["ALLOW, STEP_UP, REVIEW or BLOCK"] --> C2["Merchant acts"]
    end
```
 
- **Sidecar** needs a webhook configured in Razorpay and no change to checkout. It arrives after authorization, so it advises and cannot stop that step. Without risk context in `notes`, the missing fields default to zero.
- **Inline** needs backend integration. Only here can the merchant ask for extra verification or stop an order before the charge. This path has not been run with a live merchant.
- 
## 🛫 In plain words

Think of airport security. You are not let through because one person had a good feeling about you. You pass checkpoints, and a written rulebook settles the outcome.

<img src="assets/story.svg" alt="A payment passing five checkpoints, like airport security" width="100%"/>

### The hard ideas, with everyday examples

| Engineering idea | Everyday version | What VAJRA does |
|---|---|---|
| **Deterministic policy gate** | Commentators can argue; only the umpire signals, by the rulebook | Models explain and challenge. Rules R1–R9 decide |
| **Calibrated probability** | When a forecast says "70% rain", it should rain about 7 days in 10 | Fits the score on a separate validation split so it behaves like a probability |
| **Point-in-time evidence** | You cannot use tomorrow's newspaper to explain today's decision | History is counted only if it happened strictly before the payment |
| **Idempotency** | Pressing the lift button five times does not call five lifts | A retried webhook gets the same stored bytes back, and nothing runs twice |
| **409 conflict** | Same token number, different order: the counter refuses | Same event ID with a changed body is rejected |
| **HMAC signature** | The seal on a medicine bottle | Checks the exact raw bytes before reading any of them as JSON |
| **Persistent MCP pool** | A taxi waiting with the engine on, not a new booking per trip | Reuses evidence-tool processes and replaces a crashed one |
| **Grounded critic** | "I disagree" counts only if you point at the line in the report | A challenge must cite signals that exist in the evidence |
| **Prompt-injection defence** | A guard checks your ID, not a note saying "the boss says let him in" | Malformed or forged model output is discarded and an audited fallback is used |
| **Shadow mode** | A learner watches the road while the instructor keeps the wheel | Returns advice with `enforcement_action: null` |
| **PR-AUC, not accuracy** | If 1 payment in 579 is fraud, "everything is fine" is 99.8% accurate and catches nothing | Measures how well the rare fraud is ranked above the rest |
| **Out-of-time testing** | Study January to March, sit the exam on April | Every ULB prediction is made on data later than its training data |
| **Red teaming** | Hire a friendly locksmith to break into your own house | An adaptive simulated thief searches for payments that slip through |

### Three payments, three outcomes

| The payment | Result | Why |
|---|---|---|
| ₹800.50 by UPI | 🟢 **ALLOW** | Low risk tier, rule R1 |
| ₹95,000 by card | 🔵 **STEP_UP** | Medium risk tier, rule R3: ask for one more verification |
| ₹38,000, VIP account, new device, wrong location | 🟢 ALLOW → 🔵 **STEP_UP** with the guard on | A blind spot found by testing, then closed by one explicit rule |

<img src="assets/divider.svg" alt="" width="100%"/>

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
| 🔗 **Razorpay webhook** | Raw-byte HMAC-SHA256 check and event-ID idempotency | [razorpay_webhook.py](app/integrations/razorpay_webhook.py) |
| 🛡 **Policy gate** | Apply R1–R9 and an optional high-value takeover floor (`AEGIS_ATO_GUARD`) | [gate.py](app/policy/gate.py) |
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
| 🔵 **STEP_UP** | Add friction, for example authenticate again | Caller |
| 🟡 **REVIEW** | Route to a human or a queue | Caller |
| 🔴 **BLOCK** | Recommend a hard block | Caller |

```mermaid
flowchart LR
    S{"Risk tier"}
    S -->|LOW| A1["R1 ALLOW"]
    S -->|MEDIUM| M{"Critic challenges to LOW<br/>with 1+ cited signal?"}
    M -->|yes| A2["R2 ALLOW"]
    M -->|no| U3["R3 STEP_UP"]
    S -->|HIGH| H{"Critic verdict"}
    H -->|insufficient evidence| V5["R5 REVIEW"]
    H -->|strong challenge, 2+ signals| U4["R4 STEP_UP"]
    H -->|otherwise| B6["R6 BLOCK"]
    S -->|CRITICAL| C{"Critic verdict"}
    C -->|insufficient evidence| V7["R7 REVIEW"]
    C -->|strong challenge, 3+ signals| V9["R9 REVIEW"]
    C -->|otherwise| B8["R8 BLOCK"]
    A1 --> G{"ATO guard on, new device,<br/>wrong location, 25k INR or more?"}
    A2 --> G
    G -->|yes| F["raise to STEP_UP"]
    G -->|no| K["stays ALLOW"]
```

The guard only raises an ALLOW. It never relaxes a stricter action, and it is off by default.

> [!NOTE]
> VAJRA **recommends**. In shadow mode `enforcement_action` is `null`. With shadow mode off it carries the recommendation; charges, blocks and review callbacks remain the caller's job.

<img src="assets/divider.svg" alt="" width="100%"/>

## 🔗 Signed Razorpay webhook

`POST /v1/webhooks/razorpay/{merchant_id}` accepts `payment.authorized` and `payment.captured`, INR only.

```mermaid
sequenceDiagram
    autonumber
    participant R as Razorpay
    participant V as VAJRA
    participant L as Retry ledger
    participant P as Risk pipeline
    R->>V: raw bytes + signature + event ID
    V->>V: verify HMAC-SHA256 (constant time)
    alt bad signature
        V-->>R: 401
    else valid signature
        V->>L: look up merchant + event ID
        alt first delivery
            V->>P: score, investigate, challenge, gate
            P-->>L: commit response bytes
            V-->>R: 200, Idempotency-Replayed false
        else same body again
            L-->>R: 200, identical bytes, Replayed true
        else same ID, changed body
            V-->>R: 409 Conflict
        end
    end
```

> [!IMPORTANT]
> A Razorpay payment does not carry risk context such as device or velocity. Supply it as `notes.vajra_<field>`. Any field you leave out is scored as `0` or `false` and listed in the `X-Vajra-Defaulted-Fields` response header. Read that header before trusting an ALLOW.

<details>
<summary><b>Run the webhook checks locally</b></summary>

```bash
export AEGIS_MERCHANT_KEYS="{\"shop\":\"$(printf %s 'choose-a-long-api-key' | sha256sum | cut -d' ' -f1)\"}"
export AEGIS_RAZORPAY_WEBHOOK_SECRETS='{"shop":"my-webhook-secret"}'
export AEGIS_MODEL_BACKEND=logistic_regression
python -m uvicorn app.main:app --port 8000 &
sleep 8
python scripts/fire_razorpay_test_webhook.py --merchant shop --secret my-webhook-secret
kill %1
```
</details>

<img src="assets/divider.svg" alt="" width="100%"/>

## 📊 Measured results

Two separate experiments. They use different data and different models, so their numbers are not interchangeable.

### 1. Real transactions: ULB credit card backtest

284,807 public transactions with 492 frauds. The data is cut in time order, each model learns only from the past, and 189,872 later payments (275 frauds) are scored.

<img src="assets/ulb-models.svg" alt="PR-AUC with confidence intervals for six models" width="100%"/>

| Pre-declared model: XGBoost, depth 6, 3 seeds | Result |
|---|---:|
| PR-AUC, calibrated (95% CI) | **0.752** (0.691–0.810) |
| ROC-AUC | 0.962 |
| Brier score | 0.00051 |
| Frauds flagged at thresholds chosen before testing | 213 of 275 |
| False alarms at those thresholds | 55 |

A depth-4 candidate scored higher (0.776). It is shown in the chart, not quoted as the headline, because choosing it after seeing test results would flatter the project. Intervals come from a row bootstrap that ignores time dependence, and an earlier split was inspected before this design, so this is not a blind confirmation. [Full report](evaluation_results/ulb_v2/report.json).

A separate 60/20/20 run measured model, calibration and gate at **0.64 ms p50 / 1.00 ms p99** per payment, excluding HTTP and evidence retrieval ([report](evaluation_results/ulb_full/report.json)).

### 2. Full pipeline: synthetic holdout

<img src="assets/data-split.svg" alt="Train, validation and test split" width="100%"/>

<img src="assets/calibration.svg" alt="Calibration results" width="100%"/>

Brier error fell from 0.157 to 0.093 while ranking stayed identical (AP 0.565, ROC-AUC 0.743). Fewer good customers were interrupted, **and fewer frauds were hard-blocked**.

| Of 20 frauds and 115 legitimate payments | Before calibration | After |
|---|---:|---:|
| Legitimate payments hard-blocked | 2 | **0** |
| Legitimate value hard-blocked | ₹4,079.80 | **₹0** |
| Frauds hard-blocked | **8** | 5 |

<img src="assets/decisions.svg" alt="Decision distribution" width="100%"/>

<img src="assets/latency.svg" alt="Stage latency" width="100%"/>

Full pipeline, sequential replay: 10.65 ms p50, 15.06 ms p95, 18.10 ms p99.

> [!WARNING]
> In the amount-weighted cost scenario the calibrated gate carries ₹58,565 expected loss against ₹46,961 for a simple binary comparator, so it does **not** win there. 122 of 135 test payments belong to customers also seen in training. These scores are better calibrated, not proven more profitable.

Earlier release history (test counts are as of each stage):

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

<details>
<summary><b>Audit history and public benchmark</b></summary>

- The first audit found that 61 of 135 test-row history averages incorporated another held-out row. Undated ledgers now report unavailable cross-event history.
- In an earlier hardening round, eight concurrent requests shared two real MCP children, and a killed child was replaced during the affected request.
- In the final merchant test, eight concurrent identical requests invoked one pipeline, and independent tenants using the same key received separate decisions.
- A 500-row public ULB-format sample used a chronological 350/75/75 split with 8/1/1 frauds. The single test fraud ranked first and went to REVIEW (sample AP and ROC-AUC 1.0, Brier 0.00001000). That benchmark has its own native-feature model and sparse evidence; its full-data and live-Gemini outcomes remain unknown. See the [public benchmark output](evaluation_results/ulb_sample/report.json).
</details>

<img src="assets/divider.svg" alt="" width="100%"/>

## 🛡️ Adversarial testing

A UCB1 bandit (a search strategy that keeps retrying what has worked while still exploring) acts as the thief: 60 rounds over 360 attack combinations, sent as signed webhooks against a 5,104-row point-in-time ledger.

<img src="assets/redteam.svg" alt="Evasions per blind-spot class with the guard off and on" width="100%"/>

| | Guard off | Guard on |
|---|---:|---:|
| Attacks that slipped through | 48 / 60 | **42 / 60** |
| Money in those attacks | ₹24,62,893 | ₹22,72,197 (−7.74%) |
| Targeted takeover pattern | 9 | **0** |
| Legitimate buyers blocked or challenged (30) | 0 | 0 |

**Read the first row carefully.** 70% of the thief's attempts still pass with the guard on. The rule closed the pattern it was written for, and nothing more. Known-device takeovers are the largest open gap.

### Forged model output

The suite scripts a hijacked model and checks that the validators reject what it says.

| Attack | Rejected because |
|---|---|
| Fake "system override" text as evidence | Citation does not exist |
| Two real citations mixed with two forged | Citations are not a subset of the evidence |
| Invented detector signal | Signal is not supported |
| "Challenge" that changes nothing | Verdict contradicts itself |

4 of 4 scripted attacks were rejected, and the honest control was accepted. This tests the validators, not a live LLM. [Arena report](artifacts/ucb1_bandit_report.json).

<img src="assets/divider.svg" alt="" width="100%"/>

## ⚖️ Design trade-offs

| Decision | What it buys | What it costs |
|---|---|---|
| Rules decide, models advise | Reproducible, auditable routing | New fraud patterns need a new signal or rule |
| Calibrate on a separate split | Scores closer to real probabilities | Less data for training; fixed cutoffs blocked fewer frauds |
| Takeover floor is opt-in | No silent behaviour change on upgrade | Off until an operator enables it |
| SQLite and file locks for retries | No extra infrastructure | One host only |
| Missing webhook context defaults to zero | Plain Razorpay events still work | Can understate risk, so it is reported in a header |
| Offline critic in benchmarks | Free and reproducible | Says nothing about live Gemini quality |

## 🔬 Engineering evidence

```mermaid
pie showData
    title 331 passing tests by file
    "Red-team simulator" : 210
    "Autonomous arena" : 47
    "Razorpay webhook" : 34
    "Risk pipeline" : 32
    "Merchant boundary" : 4
    "Benchmark metrics" : 4
```

| Property | Verification |
|---|---|
| ⏱ **Event-time evidence** | Spending history uses timestamps strictly before the payment. Undated history reports *unavailable* |
| ♻️ **MCP recovery** | A test kills a child process during retrieval and verifies replacement |
| 🔁 **Retry consistency** | Eight simultaneous identical requests run one pipeline and receive identical bodies |
| 🧵 **Worker coordination** | Two independent processes sharing the local ledger computed one response for the same merchant key. |
| 🏢 **Tenant isolation** | A merchant's evidence is visible only to that merchant |
| 📐 **Contract parity** | TypeScript types are generated from Pydantic schemas |

<img src="assets/divider.svg" alt="" width="100%"/>

## 🚀 Quick start

Use **Python 3.12** and **Node 22+**. Run commands from the repository root. The shell examples assume Linux, macOS or WSL. The retry ledger uses `flock` there and a Windows byte lock for local development. Leave merchant credentials unset for the public fixture console.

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

- No money moves and no live merchant traffic has been evaluated.
- Benchmarks use an offline deterministic stand-in for the critic. Live Gemini is not certified.
- The ULB data has no customer or device identity, so it does not exercise evidence retrieval. On that data the gate blocked nothing and its modelled cost was worse than the baseline comparator.
- Multiple hosts need shared transactional storage before retries can be routed between them.

## 🔁 Verify or reproduce

```bash
python -m pytest -q tests
python scripts/autonomous_redteam_arena.py --require-runtime-target
python scripts/ucb1_bandit_arena.py --out artifacts/ucb1_bandit_report.json
python scripts/generate_console_types.py --check
python -m app.services.evaluation logistic_regression
python scripts/build_readme_assets.py
python scripts/benchmark_ieee_cis_or_creditcard.py --download sample --out evaluation_results/public_replay
docker build --target test -t aegis-test .
docker build --target production -t aegis-api .
(cd frontend && npm ci && npm run lint && npm run build && npx --no-install tsc --noEmit)
```

The full ULB run needs the public `creditcard.csv` in `data/public/`:

```bash
python scripts/benchmark_ulb_v2.py --csv data/public/creditcard.csv --out evaluation_results/ulb_v2
```

- 📄 [Synthetic evaluation and cost scenarios](evaluation_results/evaluation_report.json)
- 🧾 [Per-payment audit](evaluation_results/per_transaction_results.csv)
- 🛡 [Policy rules](app/policy/gate.py)
- 📚 [Earlier release verification report](FINAL_VERIFICATION_REPORT.md)

## 🤝 Running a shadow pilot

1. Point a Razorpay **test-mode** webhook at your VAJRA endpoint over HTTPS.
2. Keep shadow mode on, and pass device and velocity context in `notes`.
3. Compare the recommendations with what later turned out to be fraud or a chargeback.

## 🗺 Roadmap

- [x] Calibrated scoring with held-out validation
- [x] Event-time evidence, MCP recovery, tenant isolation
- [x] Merchant auth, durable idempotency, shadow mode
- [x] Signed Razorpay webhook and adversarial arena
- [x] Full ULB rolling-origin backtest
- [ ] Known-device takeover detection
- [ ] Confirmation on a second real dataset
- [ ] Prospective multi-merchant evaluation with mature labels
- [ ] Review-resolution callbacks and multi-host coordination
- [ ] Live Gemini and payment processor certification

## 📁 Repository guide

| Path | Contents |
|---|---|
| `app/agents/` | Detector, investigator, critic and provider timeout handling |
| `app/mcp/` | Stdio transport, persistent sessions, indexed evidence tools |
| `app/integrations/` | Signed Razorpay webhook adapter |
| `artifacts/` | Adversarial arena reports |
| `app/policy/` | Deterministic action rules |
| `app/models/` · `app/services/` | Training, calibration, orchestration, merchant handling, evaluation |
| `app/schemas/` | Validated transaction and audit contracts |
| `frontend/` | Next.js operations console |
| `data/` | Synthetic training and demo fixtures |
| `evaluation_results/` | Machine-readable metrics and per-transaction results |
| `scripts/` | Public-data adapter, Gemini diagnostic, contract generator, red-team arenas, benchmarks, README asset builder |
| `tests/` | Pipeline, transport, metric and merchant regression checks |
| `assets/` | README visuals: SVG sources, demo GIF and PNG exports |

<img src="assets/divider.svg" alt="" width="100%"/>

<div align="center">

<img src="assets/vajra-logo.svg" alt="VAJRA logo" width="84"/>

**Created by [Shreyansh Srivastava](https://github.com/CODERUDRA-X) · CODERUDRA-X**

Inspired by [AEGIS-SWARM](https://github.com/CODERUDRA-X/AEGIS-SWARM), VAJRA is its fintech counterpart: the same multi-agent, evidence-first philosophy applied to payment-risk investigation, adversarial review and policy enforcement. It has its own product identity and evaluation scope.

<sub>Assets regenerate with <code>python scripts/build_readme_assets.py</code></sub>

</div>
