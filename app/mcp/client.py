import math
import os
import sys
import json
import asyncio
from pathlib import Path
from contextlib import asynccontextmanager

MCP_SERVER_PATH = str(Path(__file__).resolve().parent / "server.py")

# Bounded timeout for a single MCP tool call. Previously there was NO
# timeout anywhere on session.call_tool() -- if a call genuinely hung
# (vs. merely being slow due to subprocess-spawn overhead, see the
# PERSISTENT-SESSION FIX note above), there was no way to detect or
# recover from it. 30s is generous for a local subprocess round-trip
# (which should normally take milliseconds); configurable via env var
# so this can be tuned per-environment without a code change.
MCP_CALL_TIMEOUT_SECONDS = float(os.environ.get("AEGIS_MCP_TIMEOUT_SECONDS", "30"))

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    USE_REAL_MCP = True
    print("[MCP CLIENT] `mcp` SDK found -- using real MCP subprocess/stdio path.")
except ImportError:
    USE_REAL_MCP = False
    print(
        "[MCP CLIENT] WARNING: `mcp` SDK not installed in this environment "
        "(no network access in this sandbox). Falling back to in-process "
        "tool calls that hit the SAME functions in app/mcp/evidence_tools.py "
        "(also used by app/mcp/server.py's real MCP registration), "
        "just without the stdio/subprocess transport layer. Evidence "
        "VALUES are identical either way; only the protocol path differs. "
        "Install `mcp` locally to exercise the real subprocess/stdio path."
    )


@asynccontextmanager
async def mcp_session():
    """Own the stdio transport and session in a single async task."""
    if not USE_REAL_MCP:
        yield None
        return

    server_params = StdioServerParameters(
        command=sys.executable,
        args=[MCP_SERVER_PATH],
        env={k: os.environ[k] for k in ("AEGIS_EVIDENCE_DIR",) if k in os.environ},
    )
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await asyncio.wait_for(session.initialize(), timeout=MCP_CALL_TIMEOUT_SECONDS)
            yield session


async def _call_mcp_tool_real(tool_name: str, arguments: dict, session=None) -> dict:
    """
    REAL MCP PATH. If `session` is provided, reuses it (no new
    subprocess). Otherwise spawns a fresh subprocess for this one call
    -- the original behavior, preserved exactly for callers that don't
    pass a session (single-transaction use: main.py, verify script,
    tests).

    Every call is now bounded by MCP_CALL_TIMEOUT_SECONDS via
    asyncio.wait_for -- previously unbounded, which meant a genuinely
    stuck call (as opposed to merely slow due to subprocess overhead)
    would hang the whole process with no way to detect it.
    """
    try:
        if session is not None:
            result = await asyncio.wait_for(
                session.call_tool(tool_name, arguments=arguments),
                timeout=MCP_CALL_TIMEOUT_SECONDS,
            )
        else:
            server_params = StdioServerParameters(
                command=sys.executable,
                args=[MCP_SERVER_PATH],
                env={k: os.environ[k] for k in ("AEGIS_EVIDENCE_DIR",) if k in os.environ},
            )
            async with stdio_client(server_params) as (read, write):
                async with ClientSession(read, write) as new_session:
                    await asyncio.wait_for(new_session.initialize(), timeout=MCP_CALL_TIMEOUT_SECONDS)
                    result = await asyncio.wait_for(
                        new_session.call_tool(tool_name, arguments=arguments),
                        timeout=MCP_CALL_TIMEOUT_SECONDS,
                    )

        if result.isError:
            return {"mcp_status": "tool_error"}
        if result.content and len(result.content) > 0:
            raw_data = result.content[0].text
            return json.loads(raw_data)

        return {"error": "Empty response from MCP tool", "mcp_status": "empty_response"}

    except asyncio.TimeoutError:
        raise EvidenceUnavailable("MCP tool deadline exceeded")
    except Exception as e:
        raise EvidenceUnavailable("MCP protocol interrupted") from e


def _call_mcp_tool_fallback(tool_name: str, arguments: dict) -> dict:
    """
    FALLBACK PATH (sandbox-only, used when `mcp` SDK is unavailable).
    Calls the exact same tool function from app/mcp/evidence_tools.py
    directly, in-process -- the same functions app/mcp/server.py
    registers as real MCP tools. Returns identical evidence values to
    the real MCP path -- the FastMCP @mcp.tool() decorator does not
    change what the underlying Python function returns, so this is not
    a different implementation, just a different transport (none, vs.
    subprocess/stdio/JSON-RPC).
    """
    from app.mcp import evidence_tools

    tool_fn = getattr(evidence_tools, tool_name, None)
    if tool_fn is None:
        return {"error": f"Unknown tool '{tool_name}'", "mcp_status": "not_found"}
    return tool_fn(**arguments)


async def _call_mcp_tool(tool_name: str, arguments: dict, session=None) -> dict:
    """Dispatches to the real MCP path (optionally reusing `session`) or the in-process fallback."""
    if USE_REAL_MCP:
        return await _call_mcp_tool_real(tool_name, arguments, session=session)
    return await asyncio.to_thread(_call_mcp_tool_fallback, tool_name, arguments)


async def get_customer_history(customer_id: str, session=None, *, transaction_id=None, as_of=None) -> dict:
    return await _call_mcp_tool("get_customer_history", {"customer_id": customer_id, "transaction_id": transaction_id, "as_of": as_of}, session=session)


async def get_device_history(customer_id: str, session=None, *, transaction_id=None, as_of=None) -> dict:
    return await _call_mcp_tool("get_device_history", {"customer_id": customer_id, "transaction_id": transaction_id, "as_of": as_of}, session=session)


async def get_velocity(transaction_id: str, session=None, *, customer_id=None, as_of=None) -> dict:
    return await _call_mcp_tool("get_velocity", {"transaction_id": transaction_id, "customer_id": customer_id, "as_of": as_of}, session=session)


async def get_transaction_history(customer_id: str, exclude_transaction_id: str | None = None, session=None, *, as_of=None) -> dict:
    args = {"customer_id": customer_id, "as_of": as_of}
    if exclude_transaction_id:
        args["exclude_transaction_id"] = exclude_transaction_id
    return await _call_mcp_tool("get_transaction_history", args, session=session)


async def get_chargeback_history(customer_id: str, session=None, *, transaction_id=None, as_of=None) -> dict:
    return await _call_mcp_tool("get_chargeback_history", {"customer_id": customer_id, "transaction_id": transaction_id, "as_of": as_of}, session=session)


async def gather_all_evidence(transaction_id: str, customer_id: str, session=None, as_of=None) -> dict:
    """Own one session per standalone investigation, or borrow the caller's session."""
    if USE_REAL_MCP and session is None:
        async with mcp_session() as owned:
            return await gather_all_evidence(transaction_id, customer_id, owned, as_of)
    context = {"session": session, "transaction_id": transaction_id, "as_of": as_of}
    results = {
        "customer_history": await get_customer_history(customer_id, **context),
        "device_history": await get_device_history(customer_id, **context),
        "velocity": await get_velocity(transaction_id, session, customer_id=customer_id, as_of=as_of),
        "transaction_history": await get_transaction_history(customer_id, transaction_id, session, as_of=as_of),
        "chargeback_history": await get_chargeback_history(customer_id, **context),
    }
    for name, result in results.items():
        _validate_result(name, result, customer_id, transaction_id)
        if result["mcp_status"] != "success":
            # Rebuild missing results so unexpected fields cannot contribute votes.
            results[name] = {"mcp_status": result["mcp_status"]}
            if result["mcp_status"] == "no_other_transactions":
                results[name]["customer_txn_count_seen"] = 0
    return results


_COUNT_FIELDS = {
    "customer_history": ("account_age_days", "prior_successful_txns", "prior_chargebacks", "known_device_count"),
    "device_history": ("known_device_count",),
    "velocity": ("velocity_1h", "velocity_24h", "failed_attempts_prior"),
    "transaction_history": ("customer_txn_count_seen",),
    "chargeback_history": ("prior_chargebacks",),
}


def _validate_result(name, result, customer_id, transaction_id):
    status = result.get("mcp_status") if isinstance(result, dict) else None
    if status in ("timeout", "protocol_failure", "empty_response"):
        raise EvidenceUnavailable("MCP transport interrupted")
    if status == "not_found" and name != "transaction_history":
        return
    if name == "transaction_history" and status in ("undated_history", "no_other_transactions"):
        return
    if status != "success" or result.get("customer_id") != customer_id:
        raise RuntimeError(f"Unavailable or misattributed evidence: {name}")
    for field in _COUNT_FIELDS[name]:
        value = result.get(field)
        if type(value) is not int or value < 0:
            raise ValueError(f"Invalid evidence field: {name}.{field}")
    if name == "velocity" and result.get("transaction_id") != transaction_id:
        raise ValueError("Velocity transaction mismatch")
    if name == "device_history" and result.get("multi_device_customer") is not (result["known_device_count"] >= 3):
        raise ValueError("Inconsistent device evidence")
    if name == "chargeback_history" and result.get("has_chargeback_history") is not (result["prior_chargebacks"] > 0):
        raise ValueError("Inconsistent chargeback evidence")
    if name == "transaction_history":
        amount = result.get("customer_avg_amount")
        if type(amount) not in (int, float) or not math.isfinite(amount) or amount <= 0 or not result["customer_txn_count_seen"]:
            raise ValueError("Invalid spending history")


class EvidenceUnavailable(RuntimeError):
    """Retryable service error. No policy decision has been made."""


class _SessionSlot:
    """The owner task enters and exits all AnyIO cancel scopes itself."""

    def __init__(self, factory, timeout):
        self.factory = factory
        self.timeout = timeout
        self.owner = None
        self.session = None
        self.starts = 0
        self.stop = None

    async def connect(self):
        if self.owner and not self.owner.done():
            return self.session
        await self.close()
        ready = asyncio.Event()
        self.stop = asyncio.Event()

        async def own():
            try:
                async with self.factory() as session:
                    self.session = session
                    self.starts += 1
                    ready.set()
                    await self.stop.wait()
            finally:
                ready.set()

        self.owner = asyncio.create_task(own())
        await asyncio.wait_for(ready.wait(), self.timeout)
        if self.owner.done():
            raise EvidenceUnavailable("MCP session could not open")
        return self.session

    async def close(self):
        if self.owner is None:
            return
        self.stop.set()
        owner = self.owner
        try:
            done, _ = await asyncio.wait({owner}, timeout=self.timeout)
            if not done:
                owner.cancel()
            await asyncio.gather(owner, return_exceptions=True)
        finally:
            if owner.done():
                self.owner = None
                self.session = None


class EvidencePool:
    """Loop-local pool. Each loan covers exactly one read-only evidence bundle."""

    def __init__(self, size=1, timeout=10.0, factory=mcp_session):
        if not 1 <= size <= 16 or not math.isfinite(timeout) or not 0 < timeout <= 120:
            raise ValueError("Invalid MCP pool size or timeout")
        self.slots = [_SessionSlot(factory, timeout) for _ in range(size)]
        self.free = asyncio.Queue(maxsize=size)
        self.timeout = timeout
        self.closed = True

    async def __aenter__(self):
        try:
            for slot in self.slots:
                await slot.connect()
                self.free.put_nowait(slot)
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        self.closed = False
        return self

    async def __aexit__(self, *exc):
        self.closed = True
        await asyncio.gather(*(slot.close() for slot in self.slots))

    async def investigate(self, txn, detector):
        from app.agents.investigator import investigate_async
        if self.closed:
            raise EvidenceUnavailable("Evidence service offline")
        try:
            slot = await asyncio.wait_for(self.free.get(), self.timeout)
        except asyncio.TimeoutError as exc:
            raise EvidenceUnavailable("Evidence service busy") from exc
        try:
            for attempt in range(2):
                try:
                    session = await slot.connect()
                    return await asyncio.wait_for(
                        investigate_async(txn, detector, session=session), self.timeout
                    )
                except asyncio.CancelledError:
                    await slot.close()
                    raise
                except (EvidenceUnavailable, asyncio.TimeoutError, ConnectionError) as exc:
                    await slot.close()
                    if attempt:
                        raise EvidenceUnavailable("Evidence service unavailable") from exc
        finally:
            self.free.put_nowait(slot)
