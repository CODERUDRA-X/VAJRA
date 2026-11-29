# VAJRA

![VAJRA — cyan lightning and shield on a midnight-blue background](assets/vajra-banner.png.png)

<p align="center"><strong>Evidence-Gated Payment Defense</strong><br/>Calibrated risk scoring · MCP investigation · Adversarial review · Deterministic policy</p>

<p align="center"><a href="#architecture">Architecture</a> · <a href="#engineering-evidence">Engineering evidence</a> · <a href="#measured-results">Results</a> · <a href="#run-the-demo">Quick start</a> · <a href="#integrate-a-merchant">Merchant API</a></p>

VAJRA evaluates a payment, retrieves the evidence available at its event time, challenges the initial assessment, and returns an auditable policy decision. Every recommendation carries the model score, evidence status, critic review, triggered rule and execution timings.

Built for engineers exploring fraud controls alongside existing checkout systems, VAJRA supports merchant authentication, durable retry handling and shadow evaluation. Its operations console makes individual decisions inspectable. Its evaluation harness measures fraud ranking, calibration, payment friction and modeled monetary loss.

## Architecture

The workflow follows a fixed sequence. A classifier produces the probability, the detector explains it, the investigator retrieves evidence, and the critic reviews the assessment. The policy gate owns the final action.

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

| Component | Responsibility | Implementation |
|---|---|---|
| Baseline | Train preprocessing and classifier, then calibrate on a separate validation split | [baseline.py](app/models/baseline.py) |
| Detector | Explain the model score with constrained signal references | [detector.py](app/agents/detector.py) |
| Investigator | Retrieve evidence and identify supporting and contradicting signals | [investigator.py](app/agents/investigator.py) |
| Critic | Challenge or confirm the assessment with validated evidence citations | [critic.py](app/agents/critic.py) |
| Policy gate | Apply R1–R9 and emit a closed action type | [gate.py](app/policy/gate.py) |
| Merchant boundary | Authenticate tenants and replay committed decisions | [merchant.py](app/services/merchant.py) |
| Console | Inspect fixtures, change payment amounts and examine evidence and timings | [page.tsx](frontend/app/page.tsx) |

Gemini explanations and reviews use bounded asynchronous requests with audited fallbacks. A deterministic gate makes routing reproducible for identical validated inputs. Provider-generated reviews can still vary between fresh evaluations.

## Engineering evidence

| Property | Implementation and observed verification |
|---|---|
| Event-time evidence | Historical spending uses timestamps strictly before the payment cutoff. Undated history reports its unavailable status. |
| MCP recovery | Lifespan-managed sessions reuse subprocesses. Tests terminate a child during evidence retrieval and verify replacement. |
| Retry consistency | Eight simultaneous identical merchant requests invoked one pipeline and received byte-identical bodies. |
| Worker coordination | Two independent processes sharing the local ledger computed one response for the same merchant key. |
| Tenant isolation | Evidence identifiers are namespaced. A dated snapshot was visible only to its owning tenant. |
| Contract parity | TypeScript request, response and portfolio types are generated from Pydantic schemas. |
| Verification | The final release recorded 40 passing backend tests, a passing Next.js build, lint and TypeScript checks, and browser interactions against FastAPI. |

These results describe the verified release. Commands below reproduce the checks for subsequent changes. [Verification report](FINAL_VERIFICATION_REPORT.md)

## Measured results

The reference experiment uses 900 synthetic payments with a fixed 630/135/135 train, validation and test split. The test partition includes 20 fraud and 115 legitimate payments. Measurements use logistic regression, real MCP stdio and deterministic agents.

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

The first audit found that 61 of 135 test-row history averages incorporated another held-out row. Undated ledgers now report unavailable cross-event history. In Reply 1, eight concurrent requests shared two real MCP children. A killed child was replaced during the affected request. In the final merchant test, eight concurrent identical requests invoked one pipeline, and independent tenants using the same key received separate decisions.

The final logistic classifier and preprocessing fit 630 training rows. A regularized sigmoid fit the raw log odds against labels on 135 separate validation rows. The holdout was used for paired measurement. Brier skill against the constant forecast rose from −24.78% to +26.29%. With fixed routing thresholds, hard-block recall fell from 40% to 25%. The amount-weighted scenario assigns ₹58,565.33 expected loss to the calibrated gate and ₹46,960.77 to the calibrated binary comparator. The fixed-cost simulation uses different assumptions. Neither measures collected revenue. Of 135 synthetic test transactions, 122 belong to customers also present in training. Prospective testing requires a fresh time-separated cohort with mature labels.

Reply 2 also ran a 500-row public ULB-format sample. Its chronological 350/75/75 split contained 8/1/1 frauds. The single test fraud ranked first and went to REVIEW. Sample AP and ROC-AUC were both 1.0, Brier 0.00001000. That benchmark has its own native-feature model and sparse evidence. Its full-data and live-Gemini outcomes remain unknown. See the complete archived reports and the [public benchmark output](evaluation_results/ulb_sample/report.json).

## Run the demo

Use Python 3.12 and Node 22 or newer. Run the commands from the repository root in Linux, macOS or WSL. The merchant retry ledger uses Linux file locks, so WSL or a Linux container is the supported path for merchant API testing on Windows. Leave merchant credentials unset for the public fixture console.

The current implementation retains the `AEGIS_*` configuration prefix and some historical schema identifiers. Use the variable names shown below when running VAJRA.

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
export AEGIS_MODEL_BACKEND=logistic_regression OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m uvicorn app.main:app --port 8000
```

In a second terminal run the console. Open http://localhost:3000. The slider changes the scored request. The inspector reports the actual tool statuses, agent modes, calibrated and raw probabilities, decision rule, and timings. The portfolio panel uses the shipped synthetic replay independently of the selected case.

```bash
cd frontend
npm ci
npm run build
npm start -- -H 127.0.0.1
```

Set NEXT_PUBLIC_API_URL at frontend build time and FRONTEND_URL on the API for a remote demo. The production Docker target runs the API and its MCP children. Deploy the Next application separately. A configured merchant service disables both anonymous analysis routes. Use a separate fixture deployment for the public console.

## Integrate a merchant

`POST /v1/evaluate-transaction` accepts the transaction and an optional `shadow_mode` boolean, defaulting to true. The complete request example is in [examples/evaluate.json](examples/evaluate.json).

| Contract | Behavior |
|---|---|
| `X-API-Key` | Identifies the merchant using a configured token digest |
| `Idempotency-Key` | Identifies one logical evaluation within that merchant |
| `shadow_mode: true` | Returns the recommendation with `enforcement_action: null` |
| `shadow_mode: false` | Returns the gate recommendation in `enforcement_action` for the caller to act on |
| Same key, different request | Returns HTTP 409 |
| Evidence service unavailable | Returns a retryable error |

Responses include `transaction`, `detector`, `evidence`, `critic`, `decision`, `execution_mode`, `enforcement_action`, `as_of`, `point_in_time_status`, `calibration`, `latency_ms` and `evaluated_gmv_inr`. The full contract is defined in [merchant.py](app/schemas/merchant.py). Start the API and visit `/docs` to inspect its OpenAPI documentation.

The following commands start a local merchant instance on port 8090. Production callers should use HTTPS. Generate the token once and provision it through your organization's secret manager. The service configuration contains its digest. Rotating a token under the same merchant ID preserves its retry ledger.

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

Use a unique key per logical evaluation and retain it for retries. Repeating a completed request replays its original response bytes, including timing fields. Compare the Idempotency-Replayed header. Different normalized input with the same merchant and key returns 409. Missing credentials return 401, invalid input returns 422, and a busy or unavailable service may return 503. Retry transient failures with the original key. A crash before commit can repeat an unfinished evaluation. Single-host workers coordinate using local file locks and SQLite. Mount AEGIS_STATE_DIR on persistent local storage writable by the service UID. Decisions persist until the operator removes them. Size, restrict, back up and expire this store according to the merchant's contracted retention period. Independent replicas require shared transactional coordination before routing retries across hosts.

Shadow mode defaults to true and returns a null enforcement_action. With shadow_mode set to false, enforcement_action carries the gate recommendation. Both modes return the complete audit. No gateway charge, block instruction, or REVIEW callback is sent by this service.

The shipped CSVs contain synthetic evidence. For a pilot, point AEGIS_EVIDENCE_DIR to a private directory containing transactions.csv. Match the shipped CSV columns for amounts and prior-state fields. Supply offset-aware timestamps, and use app.services.merchant.scoped_id(merchant, original_id) for both identifiers in each ledger row. Store only authorization-time snapshots there. The main model still trains on the shipped dataset. Restart workers after replacing the evidence snapshot. Without a matching record, tools report missing evidence and the result reports partial coverage. Rows at the exact cutoff are excluded from historical spend. Only use enabled Gemini calls for merchant data under an approved provider arrangement.

## Verify or reproduce

```bash
python -m pytest -q tests
python scripts/generate_console_types.py --check
python -m app.services.evaluation logistic_regression
python scripts/benchmark_ieee_cis_or_creditcard.py --download sample --out evaluation_results/public_replay
(cd frontend && npm ci && npm run lint && npm run build && npx --no-install tsc --noEmit)
docker build --target test -t aegis-test .
docker build --target production -t aegis-api .
```

The evaluation JSON includes reliability bins, confusion matrices, both PR-area definitions, GMV attribution, loss assumptions, and stage-wise latency percentiles. The CSV contains all 135 decisions. Docker commands are reproduction instructions. A Docker engine and live Gemini credentials were unavailable during release verification.

- [Evaluation and cost scenarios](evaluation_results/evaluation_report.json)
- [Per-payment audit](evaluation_results/per_transaction_results.csv)
- [Deterministic policy rules](app/policy/gate.py)
- [Integration pitch, demo and outreach](MONETIZATION_AND_OUTREACH_KIT.md)

## Repository guide

| Path | Contents |
|---|---|
| `app/agents/` | Detector, investigator, critic and provider timeout handling |
| `app/mcp/` | Stdio transport, persistent sessions and indexed evidence tools |
| `app/policy/` | Deterministic action rules |
| `app/models/` and `app/services/` | Training, calibration, orchestration, merchant handling and evaluation |
| `app/schemas/` | Validated transaction and audit contracts |
| `frontend/` | Next.js operations console |
| `data/` | Synthetic training and demo fixtures |
| `evaluation_results/` | Machine-readable metrics and per-transaction results |
| `scripts/` | Public-data adapter, Gemini diagnostic and contract generator |
| `tests/` | Pipeline, transport, metric and merchant regression checks |

## Origin and authorship

Created by **Shreyansh Srivastava · CODERUDRA-X**. VAJRA applies architectural lessons from the original AEGIS-SWARM project to payment-risk investigation, adversarial review and policy enforcement. It has its own product identity and evaluation scope. [Original AEGIS-SWARM project](https://github.com/CODERUDRA-X/AEGIS-SWARM) · [Author](https://github.com/CODERUDRA-X)
