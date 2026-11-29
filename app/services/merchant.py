"""Single-host durable decision replay. Workers must share a private local volume."""
import asyncio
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
        import fcntl  # Deployment target is Linux.
        fingerprint = digest(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False))
        stripe = digest(json.dumps([merchant, key]))[:2]
        with (self.directory / ("stripe-" + stripe)).open("a") as lock:
            deadline = time.monotonic() + 30
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise HTTPException(503, "Evaluation pending", headers={"Retry-After": "1"})
                    await asyncio.sleep(0.025)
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
