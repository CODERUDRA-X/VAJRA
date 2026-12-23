"""Razorpay webhook bridge: signature verification and payload -> Transaction mapping.

Pure functions (no I/O) so each safety property is unit-testable.

Trust model
  * The HMAC-SHA256 signature is verified over the EXACT raw request bytes, before any JSON decoding.
  * `notes` values come from the merchant's own backend (Razorpay echoes what the merchant set), and are
    reachable only after the signature passes. Razorpay's payment entity does not carry VAJRA's risk context
    (velocity, account history, device flags). Any field not supplied via `notes.vajra_<field>` is DEFAULTED
    and reported to the caller in the `X-Vajra-Defaulted-Fields` response header. Defaults are unknown-as-zero,
    not a claim about the customer.
  * No contact, email or VPA leaves this module: the customer id is Razorpay's `customer_id` or a hash.
"""
import hashlib
import hmac
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from pydantic import ValidationError

from app.schemas.transaction import Transaction

IST = timezone(timedelta(hours=5, minutes=30))  # hour_of_day is the customer's local clock; Razorpay is INR/India
SUPPORTED_EVENTS = frozenset({"payment.authorized", "payment.captured"})
METHOD_MAP = {"card": "card", "upi": "upi", "netbanking": "netbanking", "wallet": "wallet", "emi": "card"}
INT_CONTEXT = ("velocity_1h", "velocity_24h", "failed_attempts_prior", "account_age_days",
               "prior_successful_txns", "prior_chargebacks", "known_device_count")
BOOL_CONTEXT = ("new_device", "geo_mismatch", "billing_shipping_mismatch")
MAX_BODY_BYTES = 256 * 1024
EVENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")
MIN_SECRET_LENGTH = 10


class Malformed(ValueError):
    """Signed payload that cannot be mapped (the sender should fix it)."""


class Ignored(Exception):
    """Validly signed event that VAJRA deliberately does not evaluate."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def verify_signature(secret, raw_body, signature):
    """Constant-time check of X-Razorpay-Signature against the raw bytes."""
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest().encode()
    supplied = (signature or "").strip().lower().encode("utf-8", "ignore")
    return hmac.compare_digest(expected, supplied)


def parse_webhook_secrets(config, merchant_keys):
    """AEGIS_RAZORPAY_WEBHOOK_SECRETS: {"merchant": "webhook secret"}; merchants must already be onboarded."""
    secrets = json.loads(config)
    if not isinstance(secrets, dict):
        raise ValueError("Razorpay webhook secrets must be a JSON object")
    for merchant, secret in secrets.items():
        if not merchant or not isinstance(secret, str) or len(secret) < MIN_SECRET_LENGTH:
            raise ValueError("Each Razorpay webhook secret must be a string of at least 10 characters")
        if merchant not in merchant_keys:
            raise ValueError("Razorpay webhook merchant is not an onboarded merchant")
    return secrets


def paise_to_inr(amount):
    """Exact integer paise -> INR (Decimal arithmetic, no float division)."""
    if isinstance(amount, bool) or not isinstance(amount, int) or not 0 < amount <= 10**12:
        raise Malformed("amount must be a positive integer number of paise")
    return float(Decimal(amount) / Decimal(100))


def _reject_constant(name):
    raise ValueError(name)


def parse_event(raw_body):
    try:
        event = json.loads(raw_body.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise Malformed("body is not valid JSON") from exc
    if not isinstance(event, dict):
        raise Malformed("body must be a JSON object")
    return event


def _dig(value, *path):
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _context_int(value, field):
    if isinstance(value, bool):
        raise Malformed(f"notes.vajra_{field} must be a non-negative integer")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value.strip()):
        number = int(value)
    else:
        raise Malformed(f"notes.vajra_{field} must be a non-negative integer")
    if number < 0:
        raise Malformed(f"notes.vajra_{field} must be a non-negative integer")
    return number


def _context_bool(value, field):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "1", "yes"}:
        return True
    if isinstance(value, str) and value.strip().lower() in {"false", "0", "no"}:
        return False
    raise Malformed(f"notes.vajra_{field} must be true or false")


def _customer_id(entity, payment_id):
    native = entity.get("customer_id")
    if isinstance(native, str) and 0 < len(native) <= 256:
        return native
    for field in ("contact", "email", "vpa", "card_id"):
        identifier = entity.get(field)
        if isinstance(identifier, str) and identifier.strip():
            return "rzp-cust-" + hashlib.sha256(identifier.strip().lower().encode()).hexdigest()[:32]
    return ("rzp-anon-" + payment_id)[:256]


def map_event(event):
    """Return (Transaction, defaulted_field_names). Raises Ignored or Malformed."""
    name = event.get("event")
    if name not in SUPPORTED_EVENTS:
        raise Ignored(f"unsupported event: {str(name)[:64]}")
    entity = _dig(event, "payload", "payment", "entity")
    if not isinstance(entity, dict):
        raise Malformed("payload.payment.entity is missing")
    payment_id = entity.get("id")
    if not isinstance(payment_id, str) or not 0 < len(payment_id) <= 256:
        raise Malformed("payment id is missing")
    if entity.get("currency") != "INR":
        raise Ignored("unsupported currency (INR only)")
    method = METHOD_MAP.get(entity.get("method"))
    if method is None:
        raise Ignored(f"unsupported payment method: {str(entity.get('method'))[:32]}")
    amount_inr = paise_to_inr(entity.get("amount"))

    created = entity.get("created_at")
    if isinstance(created, bool) or not isinstance(created, int) or not 946684800 <= created <= 4102444800:
        raise Malformed("created_at must be epoch seconds")
    moment = datetime.fromtimestamp(created, timezone.utc)

    notes = entity.get("notes")
    notes = notes if isinstance(notes, dict) else {}  # Razorpay sends [] when there are no notes
    context, defaulted = {}, []
    for field in INT_CONTEXT:
        raw = notes.get(f"vajra_{field}")
        context[field] = _context_int(raw, field) if raw is not None else 0
        if raw is None:
            defaulted.append(field)
    for field in BOOL_CONTEXT:
        raw = notes.get(f"vajra_{field}")
        context[field] = _context_bool(raw, field) if raw is not None else False
        if raw is None:
            defaulted.append(field)
    try:
        txn = Transaction(transaction_id=payment_id, timestamp=moment, customer_id=_customer_id(entity, payment_id),
                          amount_inr=amount_inr, payment_method=method,
                          hour_of_day=moment.astimezone(IST).hour, **context)
    except ValidationError as exc:
        where = ".".join(str(part) for part in exc.errors()[0]["loc"])
        raise Malformed(f"payment failed validation at {where}") from exc
    return txn, sorted(defaulted)
