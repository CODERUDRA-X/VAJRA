"""Exercise exactly the model and structured HTTP transport configured for serving."""
import asyncio
import json
import sys
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agents._llm_timeout import ProviderFailure, StructuredOutput, generate, model_name


class Probe(StructuredOutput):
    status: Literal["ok"]


async def main():
    try:
        _, attempts = await generate('Return a JSON object with status equal to "ok".', Probe)
    except ProviderFailure as exc:
        print(json.dumps({"ok": False, "reason": exc.reason, "attempts": exc.attempts}))
        return 2 if exc.reason == "missing_key" else 1
    except ValueError:
        print(json.dumps({"ok": False, "reason": "invalid_configuration"}))
        return 2
    print(json.dumps({"ok": True, "model": model_name(), "attempts": attempts}))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
