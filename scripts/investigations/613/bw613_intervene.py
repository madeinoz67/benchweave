"""Issue #613 (ADR 0613) causal-probe interventions: one controlled change
at one boundary each, for the task-4 probes only.

author: Stephen Eaton

The measurement never loads this module. ``measure.py --probe`` loads it
beside ``bw613_probe`` and sets ``BW613_PROBE`` to a comma-separated list of
``key=value`` interventions, each named for the row whose mechanism it tests.
An intervention changes ONE thing at that row's boundary, so the same row
with and without it is a before/after comparison with a control: if the
intervention alone produces the CI signature on an otherwise quiet machine,
the signature does not depend on the runner being slow.

- ``row1_stall_ms``: the run worker stalls this long before its first
  bench-stream append after the terminal projection (the evidence-gap row).
- ``row2_slow_read_ms`` with ``row2_slow_read_nth`` (default 6): one adapter
  read takes this long. The sixth read is the first monitor read of the
  body, which carries the 50 ms poll budget (the R15 row).
- ``row4_send_hold``: the stream's first keep-alive is held inside the
  stream task's own ``await send(...)`` until the client has aborted, so
  the disconnect's cancellation lands there and not inside the generator
  (the UI abort row).
- ``row4_hold_bridge``: the first bridge deregistration is skipped, so the
  bridge outlives the test's budget (the task-3 diagnostic check).

The lifecycle row's interventions (``row3_*``) act in the child processes and
live in ``bw613_trace``.

An intervention records ``probe_*`` events in the same record as the
observations, so a reader can see where it sat in the timeline.
"""

from __future__ import annotations

import asyncio
import functools
import os
import time
from typing import Any

import bw613_probe as probe
import pytest

_DEFAULTS: dict[str, Any] = {"row2_slow_read_nth": 6}
INTERVENTIONS: dict[str, Any] = {}
_KEEP_ALIVE = ": keep-alive\n\n"


def parse(text: str) -> dict[str, Any]:
    """``k=v,k=v`` to a dict; a bare key means ``1``; a value that is not a
    number stays a string (``row3_delay_cli=plain:1500``)."""
    parsed: dict[str, Any] = {}
    for item in text.split(","):
        if not item.strip():
            continue
        key, _, value = item.partition("=")
        key, value = key.strip(), value.strip() or "1"
        try:
            parsed[key] = int(value) if value.isdigit() else float(value)
        except ValueError:
            parsed[key] = value
    return parsed


def _armed(key: str) -> bool:
    return bool(INTERVENTIONS.get(key))


def _observing() -> bool:
    return bool(probe._STATE.get("active"))


def _event(name: str, **fields: Any) -> None:
    if _observing():
        probe._STATE["events"].append(
            {"ev": name, "t": round(probe._perf_ms(), 3), "w": time.time_ns(), **fields}
        )


# --- row 1: the drain stalls after the terminal projection -----------------------


def _put_run_state(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: None) -> None:
    if str(args[3]) == "terminal":
        probe._STATE.setdefault("intervene_terminal_projected", event["t_out"])


def _append_before(event: dict[str, Any], args: tuple[Any, ...], _: dict[str, Any]) -> None:
    state = probe._STATE
    if state.get("intervene_row1_stalled") or "intervene_terminal_projected" not in state:
        return
    if not str(args[1]).startswith("bench."):
        return
    state["intervene_row1_stalled"] = True
    _event("probe_row1_stall_begin", ms=INTERVENTIONS["row1_stall_ms"])
    time.sleep(INTERVENTIONS["row1_stall_ms"] / 1000)
    _event("probe_row1_stall_end")


# --- row 2: one slow adapter read -------------------------------------------------


def _plugin_open(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: None) -> None:
    adapter = getattr(args[0], "_adapter", None)
    original = getattr(adapter, "execute", None)
    if original is None or getattr(original, "_bw613_slow", False):
        return
    delay_ms = float(INTERVENTIONS["row2_slow_read_ms"])
    nth = int(INTERVENTIONS.get("row2_slow_read_nth", 6))
    seen = 0

    @functools.wraps(original)
    async def slow_execute(envelope: dict[str, Any], context: Any) -> Any:
        nonlocal seen
        if envelope.get("verb") == "read":
            seen += 1
            if seen == nth:
                _event("probe_row2_slow_read_begin", nth=nth, ms=delay_ms)
                await asyncio.sleep(delay_ms / 1000)
                _event("probe_row2_slow_read_end", nth=nth)
        return await original(envelope, context)

    slow_execute._bw613_slow = True  # type: ignore[attr-defined]
    adapter.execute = slow_execute
    _event("probe_row2_armed", nth=nth, ms=delay_ms)


# --- row 4: cancellation inside send(), or a bridge that is never released ------


def _holding_send(send: Any) -> Any:
    """Wrap the send the stream task awaits. The first keep-alive is held
    until the client has aborted plus 20 ms: by then the server has seen the
    closed socket and the disconnect has reached the stream's cancel scope,
    so the cancellation lands inside this await."""
    state = probe._STATE

    async def holding(message: dict[str, Any]) -> None:
        held = (
            not state.get("intervene_send_held")
            and message.get("type") == "http.response.body"
            and message.get("body") == _KEEP_ALIVE.encode()
        )
        if held:
            state["intervene_send_held"] = True
            _event("probe_row4_send_hold_begin")
            deadline = time.monotonic() + 5.0
            while not state.get("intervene_client_aborted") and time.monotonic() < deadline:
                await asyncio.sleep(0.001)
            await asyncio.sleep(0.02)
            _event("probe_row4_send_hold_end")
        await send(message)

    return holding


def _wrap_streaming_call() -> None:
    from starlette.responses import StreamingResponse

    original = StreamingResponse.__call__

    @functools.wraps(original)
    async def call(self: Any, scope: Any, receive: Any, send: Any) -> None:
        if _observing() and _armed("row4_send_hold"):
            send = _holding_send(send)
        return await original(self, scope, receive, send)

    StreamingResponse.__call__ = call


def _response_close(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: None) -> None:
    headers = getattr(args[0], "headers", None) or {}
    if "text/event-stream" in str(headers.get("content-type", "")):
        probe._STATE["intervene_client_aborted"] = event["t_in"]
        _event("probe_row4_client_aborted")


def _wrap_deregister() -> None:
    from benchweave.interfaces.sessions import SessionStore

    original = SessionStore.deregister_bridge

    @functools.wraps(original)
    def deregister(self: Any, session_id: str, bench_id: str) -> None:
        state = probe._STATE
        if _observing() and _armed("row4_hold_bridge") and not state.get("intervene_bridge_held"):
            state["intervene_bridge_held"] = True
            _event("probe_row4_bridge_held")
            return
        original(self, session_id, bench_id)

    SessionStore.deregister_bridge = deregister


def _install() -> None:
    import httpx

    from benchweave.host.otdp_bridge import OTDPBridge
    from benchweave.state.store import Store

    if _armed("row1_stall_ms"):
        probe._wrap(Store, "put_run_state", _put_run_state)
        probe._wrap(Store, "append_event", lambda *_: None, _append_before)
    if _armed("row2_slow_read_ms"):
        probe._wrap(OTDPBridge, "plugin_open", _plugin_open)
    if _armed("row4_send_hold"):
        _wrap_streaming_call()
        probe._wrap(httpx.Response, "close", _response_close)
    if _armed("row4_hold_bridge"):
        _wrap_deregister()


def pytest_configure(config: pytest.Config) -> None:
    INTERVENTIONS.clear()
    INTERVENTIONS.update(_DEFAULTS)
    try:
        INTERVENTIONS.update(parse(os.environ.get("BW613_PROBE", "")))
        if os.environ.get("BW613_OUT") and any(
            key != "row2_slow_read_nth" for key in INTERVENTIONS
        ):
            _install()
    except Exception as exc:  # a probe defect must not stop the test run
        probe._STATE["install_error"] = f"intervene: {type(exc).__name__}: {exc}"[:400]


@pytest.hookimpl(trylast=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """One intervention arm per test: the flags reset when the next test starts."""
    if item.nodeid in probe.ROWS:
        for key in [k for k in probe._STATE if k.startswith("intervene_")]:
            del probe._STATE[key]
