"""Single-host durable decision replay. Workers must share a private local volume (Linux in production)."""
import asyncio
import errno
import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException


def _lock_nonblocking(handle):
    """Exclusive, non-blocking lock on an open file. Raises BlockingIOError while another holder has it.

    Linux/macOS use flock. Windows has no fcntl, so it takes a 1-byte msvcrt lock (development use)."""
    try:
        import fcntl
    except ImportError:
        import msvcrt
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EDEADLK, errno.EAGAIN):
                raise BlockingIOError(exc.errno, "lock busy") from exc
            raise
        return
    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle):
    """flock is released on close; Windows byte-range locks must be released explicitly first."""
    try:
        import fcntl  # noqa: F401
    except ImportError:
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def scoped_id(merchant, identifier):
    return "merchant." + digest(json.dumps([merchant, identifier], ensure_ascii=True))


class MerchantStore:
    def __init__(self, config, directory):
        self.keys = json.loads(config)
        if not isinstance(self.keys, dict) or any(not k or not isinstance(v, str) or
                not re.fullmatch("[0-9a-f]{64}", v) for k, v in self.keys.items()):
            raise ValueError("Merchant config requires one SHA-256 hex digest per merchant")
        if len(set(self.keys.values())) != len(self.keys):
            raise ValueError("Merchant key digest is shared")
        self.directory = Path(directory)
        if self.keys:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with closing(self.connect()) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE IF NOT EXISTS decisions (merchant TEXT, token TEXT, "
                           "fingerprint TEXT NOT NULL, body BLOB NOT NULL, PRIMARY KEY (merchant,token))")

    def connect(self):
        return sqlite3.connect(self.directory / "decisions.sqlite", isolation_level=None)

    def authenticate(self, key):
        supplied = digest(key or "")
        for merchant, expected in self.keys.items():
            if hmac.compare_digest(supplied, expected):
                return merchant
        raise HTTPException(401, "Invalid merchant credentials")

    def read(self, merchant, key):
        with closing(self.connect()) as db:
            return db.execute("SELECT fingerprint,body FROM decisions WHERE merchant=? AND token=?",
                              (merchant, key)).fetchone()

    def save(self, merchant, key, fingerprint, body):
        with closing(self.connect()) as db:
            db.execute("INSERT INTO decisions VALUES (?,?,?,?)", (merchant, key, fingerprint, body))

    async def evaluate(self, merchant, key, payload, compute):
        fingerprint = digest(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False))
        stripe = digest(json.dumps([merchant, key]))[:2]
        with (self.directory / ("stripe-" + stripe)).open("a") as lock:
            deadline = time.monotonic() + 30
            while True:
                try:
                    _lock_nonblocking(lock)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise HTTPException(503, "Evaluation pending", headers={"Retry-After": "1"})
                    await asyncio.sleep(0.025)
            try:
                cached = await asyncio.to_thread(self.read, merchant, key)
                if cached:
                    if cached[0] != fingerprint:
                        raise HTTPException(409, "Idempotency key already used with different input")
                    return cached[1], True
                body = (await compute()).model_dump_json().encode()
                # Finish the commit before releasing the OS lock, even on request cancellation.
                task = asyncio.create_task(asyncio.to_thread(self.save, merchant, key, fingerprint, body))
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    await task
                    raise
                return body, False
            finally:
                _unlock(lock)
