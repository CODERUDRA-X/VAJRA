"""Fire signed Razorpay-style webhooks at a running VAJRA and print a 4-check scorecard.

Server side (retry ledger: flock on Linux/macOS, msvcrt byte lock on Windows):
  export AEGIS_MERCHANT_KEYS='{"shop": "<sha256 of an api key>"}'
  export AEGIS_RAZORPAY_WEBHOOK_SECRETS='{"shop": "my-webhook-secret"}'
  uvicorn app.main:app --port 8000

Client:
  python scripts/fire_razorpay_test_webhook.py --merchant shop --secret my-webhook-secret

The payloads are synthetic but follow Razorpay's payment.authorized shape and are signed exactly the way
Razorpay signs (HMAC-SHA256 over the raw body). Each run uses fresh event ids, so it can be repeated.
"""
import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import uuid

import httpx


def payment_event(method, amount_paise, notes=None):
    now = int(time.time())
    entity = {"id": "pay_" + uuid.uuid4().hex[:14], "entity": "payment", "amount": amount_paise, "currency": "INR",
              "status": "authorized", "order_id": "order_" + uuid.uuid4().hex[:14], "international": False,
              "method": method, "amount_refunded": 0, "captured": False, "description": "VAJRA demo checkout",
              "email": f"buyer-{uuid.uuid4().hex[:6]}@example.com", "contact": "+919876543210",
              "notes": notes or [], "created_at": now}
    if method == "upi":
        entity["vpa"] = "buyer@okhdfc"
    else:
        entity["card_id"] = "card_" + uuid.uuid4().hex[:14]
    return {"entity": "event", "account_id": "acc_demo", "event": "payment.authorized", "contains": ["payment"],
            "payload": {"payment": {"entity": entity}}, "created_at": now}


def encode(event):
    return json.dumps(event, separators=(",", ":")).encode()


def signed_headers(secret, body, event_id):
    return {"X-Razorpay-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
            "X-Razorpay-Event-Id": event_id, "Content-Type": "application/json"}


def run_case(client, url, secret, label, method, amount_paise, notes):
    event_id = "evt_" + uuid.uuid4().hex[:16]
    event = payment_event(method, amount_paise, notes)
    body = encode(event)
    rows = []

    start = time.perf_counter()
    first = client.post(url, content=body, headers=signed_headers(secret, body, event_id))
    wall_ms = (time.perf_counter() - start) * 1000
    ok = first.status_code == 200 and first.headers.get("Idempotency-Replayed") == "false"
    detail = f"HTTP {first.status_code}"
    if first.status_code == 200:
        data = first.json()
        detail = (f"{data['decision']['action']} via {data['decision']['triggered_rule']} | mode={data['execution_mode']} "
                  f"| pipeline {data['latency_ms']['pipeline']:.1f} ms | round-trip {wall_ms:.1f} ms")
        ok = ok and data["enforcement_action"] is None
    rows.append((f"{label}: 1. valid signed webhook -> shadow verdict", ok, detail))

    second = client.post(url, content=body, headers=signed_headers(secret, body, event_id))
    same = second.status_code == 200 and second.content == first.content
    rows.append((f"{label}: 2. duplicate retry -> byte-identical replay",
                 same and second.headers.get("Idempotency-Replayed") == "true",
                 f"HTTP {second.status_code}, replayed={second.headers.get('Idempotency-Replayed')}, "
                 f"bytes identical={same}"))

    forged = payment_event(method, amount_paise * 100, notes)
    forged["payload"]["payment"]["entity"]["id"] = event["payload"]["payment"]["entity"]["id"]
    forged_body = encode(forged)
    conflict = client.post(url, content=forged_body, headers=signed_headers(secret, forged_body, event_id))
    rows.append((f"{label}: 3. tampered amount, same event id -> 409", conflict.status_code == 409,
                 f"HTTP {conflict.status_code}"))

    bad = client.post(url, content=body, headers=signed_headers("wrong-secret-value", body, "evt_" + uuid.uuid4().hex[:16]))
    rows.append((f"{label}: 4. bad signature -> 401", bad.status_code == 401, f"HTTP {bad.status_code}"))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--merchant", required=True)
    parser.add_argument("--secret", default=os.getenv("AEGIS_RAZORPAY_WEBHOOK_SECRET"),
                        help="the merchant's webhook secret (or set AEGIS_RAZORPAY_WEBHOOK_SECRET)")
    args = parser.parse_args()
    if not args.secret:
        parser.error("--secret or AEGIS_RAZORPAY_WEBHOOK_SECRET is required")
    url = f"{args.base_url.rstrip('/')}/v1/webhooks/razorpay/{args.merchant}"
    cases = [
        ("UPI Rs 800.50", "upi", 80050, {"vajra_account_age_days": "420", "vajra_prior_successful_txns": "37"}),
        ("Card Rs 95,000", "card", 9500000, {"vajra_new_device": "true", "vajra_velocity_1h": "4",
                                             "vajra_velocity_24h": "6", "vajra_account_age_days": "700"}),
    ]
    results = []
    with httpx.Client(timeout=30) as client:
        for case in cases:
            results.extend(run_case(client, url, args.secret, *case))
    width = max(len(name) for name, _, _ in results)
    print(f"\nVAJRA Razorpay webhook scorecard -> {url}\n" + "-" * (width + 12))
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  {detail}")
    passed = sum(ok for _, ok, _ in results)
    print("-" * (width + 12) + f"\n{passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
