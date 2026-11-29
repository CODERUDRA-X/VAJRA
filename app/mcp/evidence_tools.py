"""Indexed CSV evidence. All timestamps are offset-aware event times.
An event's stored prior_* fields are authorization-time snapshots. Ledgers
must contain only amounts available at event time. Outcome labels are unused.
"""
import csv
import os
from bisect import bisect_left
from datetime import datetime, timezone
from decimal import Decimal
from itertools import accumulate
from pathlib import Path
from threading import Lock

DATA_DIR = Path(os.environ.get("AEGIS_EVIDENCE_DIR", Path(__file__).resolve().parents[2] / "data"))
_lock = Lock()
_index = None


def _instant(value):
    if not value:
        return None
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("Evidence timestamps require a UTC offset")
    return stamp.astimezone(timezone.utc)


def _load_index(directory):
    events = {}
    amounts = {}
    undated = set()
    for path in (directory / "transactions.csv", directory / "demo_transactions.csv"):
        if path.name.startswith("demo_") and not path.exists():
            continue
        with path.open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                key, customer = row["transaction_id"], row["customer_id"]
                if key in events:
                    raise ValueError(f"Duplicate transaction ID in evidence store: {key}")
                stamp = _instant(row.get("timestamp"))
                events[key] = (customer, stamp, row)
                if stamp is None:
                    undated.add(customer)
                else:
                    amount = Decimal(row["amount_inr"])
                    if not amount.is_finite() or amount <= 0:
                        raise ValueError("Invalid ledger amount")
                    amounts.setdefault(customer, []).append((stamp, amount))
    history = {}
    for customer, entries in amounts.items():
        entries.sort()
        history[customer] = ([t for t, _ in entries],
                             list(accumulate((a for _, a in entries), initial=Decimal(0))))
    return events, history, undated


def _store():
    global _index
    with _lock:
        if _index is None:
            _index = _load_index(DATA_DIR)
        return _index


def _snapshot(customer_id, transaction_id, as_of, fields):
    event = _store()[0].get(transaction_id)
    if event is None or event[0] != customer_id:
        return {"mcp_status": "not_found"}
    if event[1] != _instant(as_of):
        return {"mcp_status": "timestamp_mismatch"}
    return {"customer_id": customer_id, "mcp_status": "success",
            **{key: int(event[2][key]) for key in fields}}


def get_customer_history(customer_id: str, transaction_id: str | None = None,
                         as_of: str | None = None) -> dict:
    return _snapshot(customer_id, transaction_id, as_of,
                     ("account_age_days", "prior_successful_txns", "prior_chargebacks", "known_device_count"))


def get_device_history(customer_id: str, transaction_id: str | None = None,
                       as_of: str | None = None) -> dict:
    data = _snapshot(customer_id, transaction_id, as_of, ("known_device_count",))
    if "known_device_count" in data:
        data["multi_device_customer"] = data["known_device_count"] >= 3
    return data


def get_velocity(transaction_id: str, customer_id: str | None = None, as_of: str | None = None) -> dict:
    data = _snapshot(customer_id, transaction_id, as_of,
                     ("velocity_1h", "velocity_24h", "failed_attempts_prior"))
    return {**data, "transaction_id": transaction_id}


def get_transaction_history(customer_id: str, exclude_transaction_id: str | None = None,
                            as_of: str | None = None) -> dict:
    events, histories, undated = _store()
    cutoff = _instant(as_of)
    event = events.get(exclude_transaction_id)
    if event and (event[0] != customer_id or event[1] != cutoff):
        return {"mcp_status": "timestamp_mismatch"}
    if cutoff is None or customer_id in undated:
        return {"mcp_status": "undated_history"}
    times, sums = histories.get(customer_id, ((), ()))
    count = bisect_left(times, cutoff)
    return {"customer_id": customer_id, "customer_txn_count_seen": count,
            "customer_avg_amount": float(round(sums[count] / count, 2)) if count else None,
            "mcp_status": "success" if count else "no_other_transactions"}


def get_chargeback_history(customer_id: str, transaction_id: str | None = None,
                           as_of: str | None = None) -> dict:
    data = _snapshot(customer_id, transaction_id, as_of, ("prior_chargebacks",))
    if "prior_chargebacks" in data:
        data["has_chargeback_history"] = data["prior_chargebacks"] > 0
    return data
