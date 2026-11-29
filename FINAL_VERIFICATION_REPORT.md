# AEGIS-SWARM final verification

The final release extends the verified Reply 2 archive with SHA-256 `5764da1b281991ae3c87c4a6fd049060be9e166f574309752fdd814271476751`. The release includes source, generated TypeScript contracts, the 135-row decision CSV, both benchmark reports, an executable merchant request example, the outreach kit, and predecessor audit reports.

## Engineering checks

| Check | Observed result |
|---|---|
| Backend suite | 40 tests passed. This includes real stdio MCP concurrency and child replacement. |
| Concurrent HTTP retries | Eight same-tenant requests produced one pipeline call, seven replays and identical response bytes. Replay survived reopening the ledger. |
| Worker isolation | Two independent OS processes contended for one merchant key and executed the computation once. A failed computation remained retryable. |
| Authentication and evidence | Missing and invalid credentials failed. Conflicting key reuse returned 409. Two merchants reused the same transaction and retry identifiers independently. Only the tenant owning the dated evidence snapshot received verified coverage. |
| Shadow mode | Default shadow response returned null enforcement_action. Explicit enforcement returned the recommended action. The integration leaves gateway execution to the caller. |
| Frontend contract | The generator drift check passed against Pydantic request, pipeline response and portfolio schemas. Output nullability, literal unions, records and stage names are generated from these models. |
| Production frontend | Clean dependency installation after repairing the lockfile. ESLint, Next.js 16.2.9 production build and standalone TypeScript no-emit check passed. |
| Browser integration | Headless Chromium opened the production build against FastAPI. All three fixtures returned shadow decisions, exposed MCP evidence JSON and showed stage latency. Changing the amount on the third fixture exercised the slider. Observed recommendations were REVIEW, ALLOW and ALLOW. |
| Historical evidence | The archive retains earlier audit reports, verification results and the public sample replay. Public ULB metrics come from Reply 2. |

## Held-out calibration and routing

A balanced logistic classifier trained on 630 synthetic rows. Its preprocessing saw only that training partition. A regularized logistic sigmoid learned the relationship between raw log odds and fraud outcomes on 135 separate validation transactions. Disjoint transaction identities are checked before fitting calibration. Both probabilities were evaluated on the same 135 held-out transactions, including 20 frauds.

| Measure | Raw scores, Reply 2 | Calibrated scores, final |
|---|---:|---:|
| Brier score | 0.157483745 | 0.093032977 |
| Brier skill vs training prevalence | −24.78% | +26.29% |
| Average precision / ROC-AUC | 0.565239 / 0.743478 | 0.565239 / 0.743478 |
| Fraud hard blocks | 8 of 20 | 5 of 20 |
| Legitimate hard blocks | 2 of 115 | 0 of 115 |
| Legitimate blocked GMV | ₹4,079.80 | ₹0 |
| Modeled loss saved vs each release's binary comparator | ₹7,733.91 | −₹11,604.56 |

The final gate produced 127 ALLOW, 3 STEP_UP, 0 REVIEW and 5 BLOCK decisions. The 40.93% relative reduction in Brier measures mean squared probability error. Applying the existing gate cutoffs to calibrated scores reduced intervention. Under the disclosed scenario, final policy loss was ₹58,565.33 against ₹46,960.77 for its binary comparator. The appropriate first merchant engagement is shadow evaluation with mature labels. The previously examined synthetic test set provides no independent threshold-selection evidence.

## Stage latency

The sequential synthetic replay used real MCP stdio and deterministic agents. Timings exclude model training, child startup, HTTP ingress and payment execution. Host load affects these percentiles.

| Stage | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|
| row_including_retries | 10.677 | 15.083 | 18.125 |
| baseline | 4.275 | 8.767 | 11.301 |
| detector | 0.028 | 0.053 | 0.113 |
| investigator | 6.184 | 7.678 | 9.684 |
| critic | 0.012 | 0.015 | 0.066 |
| policy | 0.009 | 0.011 | 0.022 |
| pipeline | 10.649 | 15.055 | 18.097 |

## Deployment boundaries

Idempotency covers committed successful responses across workers on a single Linux host using a shared, durable local volume. A process that dies before commit can cause unfinished work to be retried. Multiple independent database volumes cannot coordinate merchant retries. The preloaded evidence is synthetic. A merchant supplies a namespaced, dated ledger for private coverage. The console uses a separate public fixture deployment. The release does not certify a live payment processor, Gemini service, cloud container image or merchant savings. Prospective multi-merchant evaluation, review-resolution callback delivery and horizontal database coordination remain outside the implemented release.

The README provides the full setup, a repeatable two-request merchant integration and verification commands. The commercial kit includes a proposed pilot price, four named accounts and buyer roles, two outreach messages and a timed demo script.

