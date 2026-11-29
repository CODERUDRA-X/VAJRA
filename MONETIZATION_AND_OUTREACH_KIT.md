# Selling a payments-risk shadow pilot

## Initial offer

Sell a replay and integration engagement to a payments leader who can supply authorization-time features, existing decisions, and matured dispute outcomes. The deliverable is a reproducible comparison against that team's current policy, with disagreements priced in the merchant's currency. A payment gateway, dispute representment service, and labeled merchant dataset are separate integrations.

Propose a two-week, US$5,000 fixed-scope pilot for one merchant, one currency, and one payment flow. This is an opening price hypothesis. Week one covers a signed data agreement, a timestamped event export, outcome maturity, schema mapping and baseline reconciliation. Week two delivers a shadow replay, review samples, p95 latency under the agreed load and a go/no-go meeting. Ask the buyer to set their maximum fraud loss, challenge rate, false-block GMV and latency budget before looking at the results. Roll into a monthly integration and monitoring retainer only if they accept the evidence.

## Integration pitch

Mirror one authorization event to the merchant endpoint from the payments backend. Supply the original event time and a stable retry key. In shadow mode the response includes the policy recommendation, evidence status, agent execution modes and timings. The merchant keeps control of authorization. Join the saved decision to later challenge, fulfillment and dispute outcomes. Estimate impact on a chronological holdout with a label-maturity cutoff. Selection bias from existing blocks limits what the replay can say about unobserved outcomes.

Use the README's runnable request for onboarding. For a later REVIEW resolution callback, persist an analyst resolution and outbox event in the same database transaction. Deliver a signed, timestamped event with merchant ID, review ID, event ID, version and disposition. Deliver only to endpoints provisioned out of band, retry with backoff, and deduplicate by event ID at the receiver. The current release returns REVIEW synchronously. Callback delivery is a proposed follow-on milestone.

## Named prospects

These are outreach hypotheses based on public product fit. No purchasing intent, fraud rate or existing relationship is implied.

| Company | Role to approach | First question | Source |
|---|---|---|---|
| Primer | Director of product, payment orchestration | Can a shadow decision be joined to downstream PSP outcomes across two routes? | [Payment infrastructure](https://primer.io/) |
| Xsolla | Risk engineering lead, game payments | On one game and geography, which challenges have the highest legitimate abandonment? | [Gaming fraud prevention](https://xsolla.com/anti-fraud) |
| Gymshark | Head of ecommerce payments | Could one checkout market provide matured disputes and fulfillment outcomes for a false-block review? | [Checkout payment methods](https://www.gymshark.com/pages/terms-and-conditions) |
| Paddle | Engineering director, risk or merchant of record | Could a single digital-product cohort compare recurring-payment friction with chargeback exposure? | [Merchant-of-record product](https://developer.paddle.com/get-started/how-paddle-works/) |

## Two-minute Loom or X demo

| Time | Screen and narration |
|---|---|
| 0:00–0:18 | Open the console. “A legitimate payment can be expensive to decline. Here is one transaction and the exact evidence behind its recommendation.” Select the established-account case and evaluate. |
| 0:18–0:42 | Open MCP evidence. “These are the five tool statuses. The fixture is undated, so past spending amounts cannot substantiate the decision. The critic sees the missing history too.” Show one supporting or contradicting signal actually present. |
| 0:42–1:00 | Move the amount slider and evaluate. Read the returned rule, raw and calibrated probabilities, critic verdict and baseline/investigator timings. “The critic can challenge in either direction. The gate applies the rule.” |
| 1:00–1:20 | Switch to two saved terminal responses for the same merchant request. Show the replay header, equal body hashes and shadow enforcement action of null. “Eight concurrent retries exercised one pipeline execution in the test.” |
| 1:20–1:46 | Open the portfolio. “Calibration lowered Brier from 0.15748 to 0.09303. With the old thresholds hard-block recall fell from 40% to 25%. Our scenario charges the calibrated gate ₹11,604.56 more than its binary comparator.” |
| 1:46–2:00 | Close on the pilot. “Give me one timestamped payment cohort, your current decisions and matured outcomes. I'll return the disagreements, the GMV they touch, and the latency it would cost to run beside your checkout.” |

## Cold DM to a payments engineering lead

I built a risk replay service after tracing an MCP hang to subprocess churn. Its recovery test kills the evidence worker mid-request. Eight concurrent merchant retries now return one decision body from a single evaluation. Could I show your payments engineer the trace and compare it with how you handle authorization retries? The walkthrough takes two minutes.

## Cold email to a head of risk

**Subject — Which fraud-policy disagreements cost you the most?**

I built a shadow API whose critic can argue for either escalating a payment or releasing it. In a 135-payment synthetic holdout, calibration improved materially while fraud hard-block recall fell from 40% to 25%. That is the comparison I want to run on your actual margins and dispute outcomes before proposing any routing change.

Would you sponsor a two-week replay on one payment flow? You keep authorization control. I deliver a disagreement sample, legitimate GMV at risk, modeled loss against your current rules and measured p95 latency. A short scoping call would establish whether your event and dispute data can answer the question.
