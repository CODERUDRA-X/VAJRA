"""Cancelable Gemini REST requests with one total deadline per agent."""
import asyncio
import math
import os
import random
import re

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError


class StructuredOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class ProviderFailure(Exception):
    def __init__(self, reason, attempts):
        super().__init__(reason)
        self.reason = reason
        self.attempts = attempts


def model_name():
    model = os.getenv("AEGIS_GEMINI_MODEL", "gemini-3.5-flash-lite")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", model):
        raise ValueError("Invalid Gemini model name")
    return model


def audit(mode, attempts=0, reason=None):
    return {"mode": mode, "attempts": attempts, "reason": reason,
            "provider_model": model_name() if attempts else None}


async def generate(prompt, schema, *, client=None):
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise ProviderFailure("missing_key", 0)
    if client is None:
        try:
            transport = httpx.AsyncClient()
        except (ImportError, ValueError) as exc:
            raise ProviderFailure("transport_configuration", 0) from exc
        async with transport as owned:
            return await generate(prompt, schema, client=owned)
    budget = float(os.getenv("AEGIS_GEMINI_TIMEOUT_SECONDS", "12"))
    if not math.isfinite(budget) or not 0 < budget <= 120:
        raise ValueError("Invalid Gemini deadline")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name()}:generateContent"
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"temperature": 0, "maxOutputTokens": 2048,
                                    "responseMimeType": "application/json",
                                    "responseJsonSchema": schema.model_json_schema()}}
    attempts = 0

    async def request():
        nonlocal attempts
        for attempts in (1, 2, 3):
            delay = random.uniform(0.1, 0.3) * 2 ** (attempts - 1)
            try:
                response = await client.post(url, headers={"x-goog-api-key": key},
                                             json=payload, timeout=budget)
            except httpx.TransportError:
                reason = "network_failure"
            else:
                if response.is_success:
                    try:
                        candidate = response.json()["candidates"][0]
                        if candidate["finishReason"] != "STOP":
                            raise ValueError("Incomplete response")
                        parts = candidate["content"]["parts"]
                        content = "".join(p["text"] for p in parts if not p.get("thought"))
                        parsed = schema.model_validate_json(content, strict=True)
                    except (KeyError, IndexError, TypeError, ValueError, ValidationError, AttributeError) as exc:
                        raise ProviderFailure("invalid_output", attempts) from exc
                    return parsed, attempts
                reason = {401: "authentication", 403: "access_denied", 404: "model_unavailable",
                          400: "request_rejected", 429: "rate_limit"}.get(response.status_code, "provider_error")
                if response.status_code not in (408, 429, 500, 502, 503, 504):
                    raise ProviderFailure(reason, attempts)
                retry_after = response.headers.get("Retry-After")
                if retry_after:
                    from datetime import datetime, timezone
                    from email.utils import parsedate_to_datetime
                    try:
                        seconds = float(retry_after)
                    except ValueError:
                        try:
                            seconds = (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds()
                        except (ValueError, TypeError, OverflowError):
                            seconds = 0
                    delay = max(delay, seconds)
            if attempts == 3 or delay >= budget:
                raise ProviderFailure(reason, attempts)
            await asyncio.sleep(delay)

    try:
        return await asyncio.wait_for(request(), budget)
    except asyncio.TimeoutError as exc:
        raise ProviderFailure("deadline", attempts) from exc
