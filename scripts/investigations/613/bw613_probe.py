"""Issue #613 (ADR 0613) boundary probe: a pytest plugin that writes one
boundary-observation record per execution of each ledger row.

author: Stephen Eaton

The measurement runner loads it with ``-p bw613_probe``. The repository's
own pytest configuration never loads it, and the four tests under
measurement are the originals: every observation here is taken from outside
them, through three instruments.

- Log capture. One handler on the root logger keeps every WARNING-or-higher
  record with a timestamp. Logger levels are left alone, so the volume is
  what a default run emits.
- Call tracing. A handful of product functions get a wrapper that records
  entry and exit times and a few arguments. The wrapper adds two clock reads
  and a list append per call. It changes no argument and no result.
- Post-hoc reads. After the teardown phase the plugin reads the files and
  the SQLite databases the test left behind.

Child processes (the lifecycle row's daemon and its two stop CLIs) are
traced by ``bw613_trace`` through ``sitecustomize``; this plugin covers the
pytest process only.

The plugin is inert unless ``BW613_OUT`` names a directory, and it records
only the four ledger rows. One JSON file lands per test, named
``<BW613_TRIAL>__<node id>.json`` under ``BW613_OUT/_plugin``. The runner
merges each with its environment, timing and junit evidence.

Timestamps: ``t`` values are ``time.perf_counter_ns()`` relative to the test's
setup, in milliseconds. ``w`` values are ``time.time_ns()``, the one base the
child-process traces share.
"""

from __future__ import annotations

import contextlib
import functools
import gc
import json
import logging
import os
import re
import sqlite3
import subprocess
import time
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

ROWS: dict[str, int] = {
    "tests/integration/test_event_recovery.py::test_evidence_storage_failure_emits_evidence_gap": 1,
    "tests/integration/test_run_activation.py::test_r15_fast_bench_signal_degrades_loudly": 2,
    "tests/cli/test_lifecycle.py::test_l11_two_concurrent_stops_one_action_truthful_reports": 3,
    "tests/interfaces_ui/test_ui_stream.py::test_abort_deregisters_and_the_pair_starts_clean": 4,
}

_TEXT_CAP = 6000
_LOG_CAP = 300
_EVENT_CAP = 400

_STATE: dict[str, Any] = {"active": False}
_INSTALLED = False


def _perf_ms() -> float:
    return (time.perf_counter_ns() - _STATE["t0"]) / 1e6


def _short(text: str, cap: int = 240) -> str:
    return text if len(text) <= cap else text[: cap - 1] + "…"


# --- tracing ---------------------------------------------------------------------


def _wrap(
    owner: Any,
    name: str,
    after: Callable[[dict[str, Any], tuple[Any, ...], dict[str, Any], Any], None],
    before: Callable[[dict[str, Any], tuple[Any, ...], dict[str, Any]], None] | None = None,
) -> None:
    """Wrap ``owner.name``. The wrapper is transparent when no row is active."""
    original = getattr(owner, name)

    @functools.wraps(original)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if not _STATE["active"]:
            return original(*args, **kwargs)
        event: dict[str, Any] = {"t_in": _perf_ms(), "w_in": time.time_ns()}
        if before is not None:
            # Every hook is contained: the probe never breaks the path it observes.
            with contextlib.suppress(Exception):
                before(event, args, kwargs)
        try:
            result = original(*args, **kwargs)
        except BaseException as exc:
            event["t_out"] = _perf_ms()
            event["w_out"] = time.time_ns()
            event["raised"] = _short(f"{type(exc).__name__}: {exc}")
            with contextlib.suppress(Exception):
                after(event, args, kwargs, None)
            raise
        event["t_out"] = _perf_ms()
        event["w_out"] = time.time_ns()
        with contextlib.suppress(Exception):
            after(event, args, kwargs, result)
        return result

    setattr(owner, name, wrapper)


def _ev(name: str, event: dict[str, Any], **fields: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"ev": name, "t": round(event["t_out"], 3), "w": event["w_out"]}
    if "raised" in event:
        row["raised"] = event["raised"]
    row.update(fields)
    return row


def _fresh() -> dict[str, Any]:
    return {
        "events": [],
        "logs": [],
        "warnings": [],
        "monitors": [],
        "tick_attempts": 0,
        "tick_rejections": 0,
        "first_terminal_visible": {},
        "bench_seen": {},
        "proc_index": {},
        "reports": {},
        "probe_errors": [],
    }


# --- store hooks -----------------------------------------------------------------


def _put_run_state(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: Any) -> None:
    _STATE["events"].append(_ev("run_state", event, run=str(args[1]), state=str(args[3])))


def _get_run_state(event: dict[str, Any], args: tuple[Any, ...], _: Any, result: Any) -> None:
    if isinstance(result, dict) and result.get("state") == "terminal":
        _STATE["first_terminal_visible"].setdefault(
            str(args[1]), {"t": round(event["t_out"], 3), "w": event["w_out"]}
        )


def _append_event(event: dict[str, Any], args: tuple[Any, ...], _: Any, result: Any) -> None:
    stream = str(args[1])
    envelope = args[2] if len(args) > 2 else {}
    if not stream.startswith("bench.") or not isinstance(envelope, dict):
        return
    _STATE["events"].append(
        _ev(
            "append_event",
            event,
            stream=stream,
            kind=envelope.get("kind"),
            run=envelope.get("run_id"),
            seq=result,
            t_in=round(event["t_in"], 3),
        )
    )


def _read_events_after(event: dict[str, Any], args: tuple[Any, ...], _: Any, result: Any) -> None:
    if not str(args[1]).startswith("bench."):
        return
    events = [e for e in (result or ()) if isinstance(e, dict)]
    _STATE["events"].append(
        _ev(
            "bench_read",
            event,
            stream=str(args[1]),
            n=len(events),
            kinds=[str(e.get("kind")) for e in events],
            t_in=round(event["t_in"], 3),
        )
    )


# --- monitor and protection hooks ------------------------------------------------


def _tick_before(event: dict[str, Any], args: tuple[Any, ...], _: dict[str, Any]) -> None:
    monitor = args[0]
    for slot in _STATE["monitors"]:
        if slot["monitor"] is monitor:
            break
    else:
        slot = {"monitor": monitor, "run": str(getattr(monitor, "run_id", "?"))}
        _STATE["monitors"].append(slot)
    event["slot"] = slot
    event["retaining"] = (
        getattr(monitor, "retain", None) is not None
        and not getattr(monitor, "in_tick", False)
        and getattr(monitor, "phase", "idle") != "idle"
    )
    event["failures_before"] = int(getattr(monitor, "retention_failures", 0))


def _tick_after(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: Any) -> None:
    if not event["retaining"]:
        return
    _STATE["tick_attempts"] += 1
    delta = int(getattr(args[0], "retention_failures", 0)) - int(event["failures_before"])
    if delta > 0:
        _STATE["tick_rejections"] += delta
        slot = event["slot"]
        if "first_rejection" not in slot:
            slot["first_rejection"] = {
                "t": round(event["t_out"], 3),
                "attempt": _STATE["tick_attempts"],
                "w": event["w_out"],
            }


def _protection_enter(event: dict[str, Any], _: tuple[Any, ...], __: Any, result: Any) -> None:
    if result is None:
        return
    _STATE["events"].append(
        _ev(
            "protection",
            event,
            dur=round(event["t_out"] - event["t_in"], 3),
            safe_state=str(getattr(result, "safe_state", "?")),
            reasons=[_short(str(r)) for r in getattr(result, "reasons", [])][:12],
            actions=[
                {"id": str(a.get("id")), "status": str(a.get("status")), "error": a.get("error")}
                for a in getattr(result, "actions", [])
            ],
        )
    )


def _dispatch_before(event: dict[str, Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
    request = args[1]
    event["verb"] = str(getattr(request, "verb", "?")).rsplit(".", 1)[-1]
    event["op"] = _short(str(getattr(request, "operation_id", "?")), 80)
    try:
        services = args[0]._services
        now_ns = int(services.monotonic() * 1_000_000_000)
        event["margin_ms"] = round((int(kwargs["deadline_ns"]) - now_ns) / 1e6, 3)
    except Exception:
        event["margin_ms"] = None


def _dispatch_after(event: dict[str, Any], args: tuple[Any, ...], _: Any, result: Any) -> None:
    if event.get("verb") is None:
        return
    error = getattr(result, "error", None)
    _STATE["events"].append(
        _ev(
            "dispatch",
            event,
            verb=event["verb"],
            op=event["op"],
            dur=round(event["t_out"] - event["t_in"], 3),
            margin_ms=event.get("margin_ms"),
            status=getattr(getattr(result, "status", None), "value", None),
            code=getattr(getattr(error, "code", None), "value", None),
            dispatch_state=getattr(getattr(error, "dispatch_state", None), "value", None),
            failed=bool(getattr(args[0], "_failed", False)),
            t_in=round(event["t_in"], 3),
        )
    )


# --- session bridge hooks --------------------------------------------------------


def _sid(value: Any) -> str:
    return str(value)[:8] + "…"


def _register_bridge(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: None) -> None:
    _STATE["events"].append(
        _ev("bridge_register", event, session=_sid(args[1]), bench=str(args[2]))
    )


def _deregister_bridge(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: None) -> None:
    _STATE["events"].append(
        _ev(
            "bridge_deregister",
            event,
            session=_sid(args[1]),
            bench=str(args[2]),
            t_in=round(event["t_in"], 3),
        )
    )


def _bridge_benches(event: dict[str, Any], args: tuple[Any, ...], _: Any, result: Any) -> None:
    session = _sid(args[1])
    held = sorted(str(b) for b in (result or ()))
    if _STATE["bench_seen"].get(session) != held:
        _STATE["bench_seen"][session] = held
        _STATE["events"].append(
            _ev("bridge_benches", event, session=session, held=held, t_in=round(event["t_in"], 3))
        )


def _response_close(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: None) -> None:
    response = args[0]
    headers = getattr(response, "headers", None) or {}
    if "text/event-stream" not in str(headers.get("content-type", "")):
        return
    _STATE["events"].append(
        _ev(
            "client_stream_close",
            event,
            status=getattr(response, "status_code", None),
            t_in=round(event["t_in"], 3),
        )
    )


# --- server-side stream teardown -------------------------------------------------


def _wrap_async(owner: Any, name: str, event_name: str) -> None:
    """Record when an async method's coroutine finishes, and how. The
    coroutine body is untouched; only its completion is observed."""
    original = getattr(owner, name)

    @functools.wraps(original)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        if not _STATE["active"]:
            return await original(*args, **kwargs)
        started = _perf_ms()
        raised: str | None = None
        try:
            return await original(*args, **kwargs)
        except BaseException as exc:
            raised = type(exc).__name__
            raise
        finally:
            _STATE["events"].append(
                {
                    "ev": event_name,
                    "t": round(_perf_ms(), 3),
                    "t_in": round(started, 3),
                    "w": time.time_ns(),
                    "raised": raised,
                }
            )

    setattr(owner, name, wrapper)


def _connection_lost(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: None) -> None:
    cycle = getattr(args[0], "cycle", None)
    open_cycle = cycle is not None and not getattr(cycle, "response_complete", True)
    _STATE["events"].append(
        _ev(
            "server_connection_lost",
            event,
            open_cycle=open_cycle,
            exc=type(args[1]).__name__ if len(args) > 1 and args[1] is not None else None,
            t_in=round(event["t_in"], 3),
        )
    )


def _server_eof(event: dict[str, Any], _: tuple[Any, ...], __: Any, ___: None) -> None:
    _STATE["events"].append(_ev("server_eof", event, t_in=round(event["t_in"], 3)))


def _asyncgen_finalized(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: None) -> None:
    code = getattr(args[1], "ag_code", None) if len(args) > 1 else None
    _STATE["events"].append(
        _ev(
            "asyncgen_finalized",
            event,
            name=code.co_name if code is not None else None,
            t_in=round(event["t_in"], 3),
        )
    )


def _gc_event(phase: str, info: dict[str, Any]) -> None:
    """Generation-0 collections run many times a second and say nothing; the
    older generations are the ones that can free a generator stuck in a
    reference cycle, so only those are kept."""
    if phase == "start" and _STATE["active"] and info["generation"] >= 1:
        _STATE["events"].append(
            {"ev": "cyclic_gc", "t": round(_perf_ms(), 3), "gen": info["generation"]}
        )


# --- subprocess hooks ------------------------------------------------------------


def _popen_init(event: dict[str, Any], args: tuple[Any, ...], _: Any, __: None) -> None:
    proc = args[0]
    argv = [str(a) for a in (getattr(proc, "args", None) or [])]
    if not any("benchweave" in a for a in argv):
        return
    index = len(_STATE["proc_index"])
    _STATE["proc_index"][id(proc)] = index
    _STATE["events"].append(
        _ev(
            "spawn",
            event,
            index=index,
            argv=[a if len(a) <= 60 else a[:30] + "…" + a[-25:] for a in argv if "=" not in a][:8],
            t_in=round(event["t_in"], 3),
        )
    )


def _communicate(event: dict[str, Any], args: tuple[Any, ...], _: Any, result: Any) -> None:
    proc = args[0]
    index = _STATE["proc_index"].get(id(proc))
    if index is None:
        return
    text = "" if result is None else str(result[0] or "")
    _STATE["events"].append(
        _ev(
            "proc_exit",
            event,
            index=index,
            returncode=proc.returncode,
            out=_short(text, _TEXT_CAP),
            t_in=round(event["t_in"], 3),
        )
    )


# --- log and warning capture -----------------------------------------------------


class _Capture(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if not _STATE["active"]:
            return
        try:
            message = record.getMessage()
        except Exception:  # an unformattable record is still an observation
            message = "<unformattable log record>"
        _STATE["logs"].append(
            {
                "t": round(_perf_ms(), 3),
                "w": time.time_ns(),
                "level": record.levelname,
                "logger": record.name,
                "msg": _short(message, 400),
            }
        )
        if len(_STATE["logs"]) > 2000:
            del _STATE["logs"][1000:]


def _install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    import asyncio

    import httpx

    from benchweave.control.coordinator import _RunMonitor
    from benchweave.control.protection import ProtectionEngine
    from benchweave.host.otdp_bridge import OTDPBridge
    from benchweave.interfaces.sessions import SessionStore
    from benchweave.state.store import Store

    _wrap(Store, "put_run_state", _put_run_state)
    _wrap(Store, "get_run_state", _get_run_state)
    _wrap(Store, "append_event", _append_event)
    _wrap(Store, "read_events_after", _read_events_after)
    _wrap(_RunMonitor, "tick", _tick_after, _tick_before)
    _wrap(ProtectionEngine, "enter", _protection_enter)
    _wrap(OTDPBridge, "dispatch", _dispatch_after, _dispatch_before)
    _wrap(SessionStore, "register_bridge", _register_bridge)
    _wrap(SessionStore, "deregister_bridge", _deregister_bridge)
    _wrap(SessionStore, "bridge_benches", _bridge_benches)
    _wrap(httpx.Response, "close", _response_close)
    _wrap(subprocess.Popen, "__init__", _popen_init)
    _wrap(subprocess.Popen, "communicate", _communicate)
    from starlette.responses import StreamingResponse
    from uvicorn.protocols.http.h11_impl import H11Protocol

    _wrap(H11Protocol, "connection_lost", _connection_lost)
    _wrap(H11Protocol, "eof_received", _server_eof)
    _wrap_async(StreamingResponse, "stream_response", "stream_response_end")
    _wrap_async(StreamingResponse, "listen_for_disconnect", "listen_disconnect_end")
    # The event loop's finalizer hook runs when the collector frees an
    # async generator; the loop then closes it on its next iteration, which
    # is when such a generator's ``finally`` runs.
    _wrap(asyncio.BaseEventLoop, "_asyncgen_finalizer_hook", _asyncgen_finalized)
    capture = _Capture()
    logging.getLogger().addHandler(capture)
    # uvicorn's loggers do not propagate to the root, so they need the
    # handler on their own parent to be observed.
    logging.getLogger("uvicorn").addHandler(capture)
    gc.callbacks.append(_gc_event)
    _INSTALLED = True


# --- post-hoc reads --------------------------------------------------------------


def _short_json(value: Any) -> Any:
    if not isinstance(value, str) or value[:1] not in "{[":
        return value
    try:
        decoded = json.loads(value)
    except ValueError:
        return _short(value, 200)
    return decoded


_SUFFIXES = (".sqlite", ".db", ".pid", ".stop", ".hold", ".supervision.jsonl", ".log")


def _recent_files(basetemp: Path, since_ns: int) -> list[Path]:
    """Database, supervision and log files under pytest's basetemp that the
    test touched after ``since_ns``. Depth-bounded: one tmp root per
    fixture, an xdist worker directory above it, nothing deeper than a
    data directory."""
    found: list[Path] = []
    base_depth = len(basetemp.parts)
    for dirpath, dirnames, filenames in os.walk(basetemp):
        if len(Path(dirpath).parts) - base_depth >= 4:
            dirnames[:] = []
        for name in filenames:
            if not name.endswith(_SUFFIXES):
                continue
            path = Path(dirpath) / name
            try:
                if path.stat().st_mtime_ns >= since_ns:
                    found.append(path)
            except OSError:
                continue
    return sorted(found)


def _database_observations(basetemp: Path, since_ns: int) -> dict[str, Any]:
    """Read-only over every SQLite database and supervision file the test
    left under pytest's basetemp. Column names come from the cursor, so no
    schema is assumed."""
    out: dict[str, Any] = {"databases": {}, "files": {}}
    recent = _recent_files(basetemp, since_ns)
    for db in [p for p in recent if p.name.endswith((".sqlite", ".db"))]:
        entry: dict[str, Any] = {}
        conn: sqlite3.Connection | None = None
        for target in (f"file:{db}?mode=ro", str(db)):
            try:
                conn = sqlite3.connect(target, uri=target.startswith("file:"), timeout=5.0)
                conn.execute("SELECT 1").fetchone()
                break
            except sqlite3.Error as exc:
                entry["error"] = _short(str(exc))
                if conn is not None:
                    conn.close()
                    conn = None
        if conn is None:
            out["databases"][db.name] = entry
            continue
        try:
            conn.row_factory = sqlite3.Row
            tables = {
                str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "runs" in tables:
                runs = []
                cursor = conn.execute("SELECT * FROM runs")
                columns = [str(column[0]) for column in cursor.description or ()]
                for row in cursor:
                    shaped: dict[str, Any] = {}
                    for key in columns:
                        value = row[key]
                        if isinstance(value, str) and value[:1] in "{[":
                            decoded = _short_json(value)
                            if "terminal" in key and isinstance(decoded, dict):
                                decoded = {
                                    k2: decoded.get(k2)
                                    for k2 in ("outcome", "body_outcome", "safe_state", "reasons")
                                    if k2 in decoded
                                }
                            shaped[key] = decoded
                        elif key in ("run_id", "principal_id", "started_at", "tombstoned"):
                            shaped[key] = value
                    runs.append(shaped)
                entry["runs"] = runs
            if "run_states" in tables:
                entry["run_states"] = [dict(r) for r in conn.execute("SELECT * FROM run_states")]
            if "events" in tables:
                streams: dict[str, Any] = {}
                for row in conn.execute(
                    "SELECT stream_id, sequence, event_json FROM events"
                    " ORDER BY stream_id, sequence"
                ):
                    stream = str(row["stream_id"])
                    try:
                        envelope = json.loads(row["event_json"])
                    except ValueError:
                        envelope = {}
                    if stream.startswith("bench."):
                        streams.setdefault(stream, []).append(
                            {
                                "seq": int(row["sequence"]),
                                "kind": envelope.get("kind"),
                                "run": envelope.get("run_id"),
                            }
                        )
                        continue
                    summary = streams.setdefault(stream, {"n": 0, "kinds": {}, "not_ok": []})
                    summary["n"] += 1
                    kind = str(envelope.get("kind"))
                    summary["kinds"][kind] = summary["kinds"].get(kind, 0) + 1
                    status = envelope.get("status")
                    if status not in (None, "ok"):
                        summary["not_ok"].append(
                            {
                                "seq": int(row["sequence"]),
                                "kind": kind,
                                "status": status,
                                "error_code": envelope.get("error_code"),
                                "dispatch_state": envelope.get("dispatch_state"),
                                "step": envelope.get("step_id") or envelope.get("step"),
                            }
                        )
                entry["streams"] = streams
            if "evidence" in tables:
                entry["evidence_rows"] = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT context_key, kind, COUNT(*) AS n FROM evidence"
                        " GROUP BY context_key, kind ORDER BY context_key, kind"
                    )
                ]
        except sqlite3.Error as exc:
            entry["error"] = _short(str(exc))
        finally:
            conn.close()
        out["databases"][db.name] = entry
    for path in [p for p in recent if not p.name.endswith((".sqlite", ".db"))]:
        if path.name.endswith(".supervision.jsonl"):
            rows = []
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    rows.append({"unparseable": _short(line)})
            out["files"][path.name] = rows[-60:]
        else:
            out["files"][path.name] = _short(path.read_text(encoding="utf-8", errors="replace"))
    return out


# --- pytest hooks ----------------------------------------------------------------


def pytest_configure(config: pytest.Config) -> None:
    if not os.environ.get("BW613_OUT"):
        return
    try:
        _install()
    except Exception as exc:  # an install defect must not stop the test run
        _STATE["install_error"] = f"{type(exc).__name__}: {exc}"[:400]
    # Under pytest-xdist every worker configures the plugin: one marker per
    # worker, so the runner records the worker count that actually ran.
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if worker:
        with contextlib.suppress(OSError):
            markers = Path(os.environ["BW613_OUT"]) / "_plugin"
            markers.mkdir(parents=True, exist_ok=True)
            (markers / f"_worker-{worker}").touch()


def pytest_runtest_setup(item: pytest.Item) -> None:
    if item.nodeid not in ROWS:
        _STATE["active"] = False
        return
    _STATE.update(_fresh())
    _STATE.update(
        active=True,
        nodeid=item.nodeid,
        row=ROWS[item.nodeid],
        t0=time.perf_counter_ns(),
        setup_wall=time.time_ns(),
    )


def pytest_warning_recorded(
    warning_message: warnings.WarningMessage, when: str, nodeid: str, location: Any
) -> None:
    if not _STATE["active"] or len(_STATE["warnings"]) >= 60:
        return
    category = warning_message.category.__name__ if warning_message.category else "?"
    message = _short(str(warning_message.message), 200)
    if not any(w["category"] == category and w["msg"] == message for w in _STATE["warnings"]):
        _STATE["warnings"].append({"category": category, "msg": message, "when": when})


def _signature(report: pytest.TestReport) -> dict[str, Any]:
    crash = getattr(report.longrepr, "reprcrash", None)
    text = str(getattr(crash, "message", "") or "") or str(report.longrepr)
    lines = [line[1:].strip() for line in text.splitlines() if line.startswith("E ")]
    return {
        "outcome": report.outcome,
        "path": report.location[0],
        "lineno": getattr(crash, "lineno", None),
        "e_lines": [_short(line, 400) for line in lines[:6]],
        "message": _short(text, 1200),
        # pytest's own captured output for the phase (captured stderr, log,
        # warnings): what a reader of the CI log would have seen.
        "captured": {
            title: _short(content, 4000) for title, content in report.sections if content.strip()
        },
    }


def _boundaries() -> dict[str, Any]:
    """Fold the raw event list into the row's boundary observations."""
    st = _STATE
    events: list[dict[str, Any]] = st["events"]
    row = st["row"]
    out: dict[str, Any] = {
        "monitors": [
            {
                "run": slot["run"],
                "first_rejection": slot.get("first_rejection"),
                "retention_failures": int(getattr(slot["monitor"], "retention_failures", 0)),
                "violations": [_short(str(v)) for v in getattr(slot["monitor"], "violations", [])][
                    :8
                ],
                "cause": getattr(slot["monitor"], "cause", None),
            }
            for slot in st["monitors"]
        ],
        "retention_attempts": st["tick_attempts"],
        "retention_rejections": st["tick_rejections"],
    }
    dispatches = [e for e in events if e["ev"] == "dispatch"]
    if dispatches:
        durations = sorted(float(d["dur"]) for d in dispatches)
        margins = [d["margin_ms"] for d in dispatches if d.get("margin_ms") is not None]
        out["dispatches"] = {
            "n": len(dispatches),
            "max_dur_ms": durations[-1],
            "median_dur_ms": durations[len(durations) // 2],
            "min_margin_ms": min(margins) if margins else None,
            "over_budget": [
                d
                for d in dispatches
                if d.get("margin_ms") is not None and d["dur"] > d["margin_ms"]
            ][:12],
            "not_ok": [d for d in dispatches if d.get("status") != "ok"][:12],
            "poisoned_after": any(d.get("failed") for d in dispatches),
        }
    protection = [e for e in events if e["ev"] == "protection"]
    if protection:
        out["protection"] = protection

    bench = [e for e in events if e["ev"] == "append_event"]
    projected = [e for e in events if e["ev"] == "run_state" and e["state"] == "terminal"]
    if row == 1:
        run = projected[0]["run"] if projected else None
        gap = [e for e in bench if e["kind"] == "evidence_gap"]
        drain_changed = [e for e in bench if projected and e["t_in"] >= projected[0]["t"]]
        reads = [e for e in events if e["ev"] == "bench_read"]
        ordering: dict[str, Any] = {
            "run": run,
            "terminal_projected_ms": projected[0]["t"] if projected else None,
            "terminal_first_visible_ms": st["first_terminal_visible"].get(run, {}).get("t")
            if run
            else None,
            "drain_appends_after_terminal_ms": [e["t"] for e in drain_changed[:4]],
            "gap_appended_ms": gap[0]["t"] if gap else None,
            "gap_appended_wall_ns": gap[0]["w"] if gap else None,
            "bench_reads": reads[:8],
        }
        visible = ordering["terminal_first_visible_ms"]
        if ordering["terminal_projected_ms"] is not None and gap:
            ordering["gap_after_terminal_projection_ms"] = round(
                ordering["gap_appended_ms"] - ordering["terminal_projected_ms"], 3
            )
            if visible is not None:
                ordering["gap_after_terminal_visible_ms"] = round(
                    ordering["gap_appended_ms"] - visible, 3
                )
                after_visible = [r for r in reads if r["t_in"] >= visible]
                if after_visible:
                    ordering["first_read_after_visible_minus_gap_ms"] = round(
                        after_visible[0]["t_in"] - ordering["gap_appended_ms"], 3
                    )
                    ordering["first_read_after_visible_saw_gap"] = (
                        "evidence_gap" in after_visible[0]["kinds"]
                    )
        out["ordering"] = ordering
    elif row == 4:

        def events_of(name: str) -> list[dict[str, Any]]:
            return [e for e in events if e["ev"] == name]

        closes = events_of("client_stream_close")
        deregisters = events_of("bridge_deregister")
        held = events_of("bridge_benches")
        bridge: dict[str, Any] = {
            "registers": events_of("bridge_register"),
            "deregisters": deregisters,
            "client_stream_closes": closes,
            "bridge_benches_transitions": held[:40],
            "last_bridge_benches": held[-1] if held else None,
        }
        after_abort = [d for d in deregisters if closes and d["t"] >= closes[0]["t_in"]]
        if after_abort:
            bridge["abort_to_deregister_ms"] = round(after_abort[0]["t"] - closes[0]["t_in"], 3)
            bridge["deregister_wall_ns"] = after_abort[0]["w"]
        if closes:
            bridge["abort_wall_ns"] = closes[0]["w"]
            # The server side of the same abort, each against the client's close.
            abort = closes[0]["t_in"]
            bridge["after_abort"] = [
                e for e in events if e.get("t_in", e["t"]) >= abort and e["ev"] != "cyclic_gc"
            ][:40]
            lost = [e for e in bridge["after_abort"] if e["ev"] == "server_connection_lost"]
            if lost:
                bridge["abort_to_server_connection_lost_ms"] = round(lost[0]["t_in"] - abort, 3)
        bridge["cyclic_gc_generations_seen"] = sorted(
            {e["gen"] for e in events if e["ev"] == "cyclic_gc"}
        )
        out["bridge"] = bridge
    elif row == 3:
        out["processes"] = [e for e in events if e["ev"] in ("spawn", "proc_exit")]
    return out


def _write(record: dict[str, Any], phase: str) -> None:
    out = Path(os.environ["BW613_OUT"]) / "_plugin"
    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", record["test_id"])[-96:]
    (out / f"{record['trial_id'] or 'notrial'}__{stem}.{phase}.json").write_text(
        json.dumps(record, sort_keys=True, default=str), encoding="utf-8"
    )


def _guard(label: str, build: Callable[[], Any]) -> Any:
    """Run one record-building step. A probe defect is written into the
    record and the test's own result stands: the probe never breaks the run
    it observes."""
    try:
        return build()
    except Exception as exc:
        _STATE.setdefault("probe_errors", []).append(f"{label}: {type(exc).__name__}: {exc}"[:300])
        return None


def _record() -> dict[str, Any]:
    reports = _STATE["reports"]
    record: dict[str, Any] = {
        "schema": "bw613-plugin-record/1",
        "trial_id": os.environ.get("BW613_TRIAL"),
        "row": _STATE["row"],
        "test_id": _STATE["nodeid"],
        "setup_wall_ns": _STATE["setup_wall"],
        "boundaries": _guard("boundaries", _boundaries) or {},
        "events": _STATE["events"][:_EVENT_CAP],
        "logs": _STATE["logs"][-_LOG_CAP:],
        "warnings": _STATE["warnings"],
        "failures": {name: _signature(rep) for name, rep in reports.items() if rep.failed},
        "phases": {
            name: {"outcome": rep.outcome, "duration_ms": round(rep.duration * 1000, 3)}
            for name, rep in reports.items()
        },
    }
    if _STATE.get("probe_errors"):
        record["probe_errors"] = _STATE["probe_errors"]
    if _STATE.get("install_error"):
        record["install_error"] = _STATE["install_error"]
    return record


def _basetemp(item: pytest.Item) -> Path | None:
    """pytest's temp root, read while the test's request is still alive."""
    with contextlib.suppress(Exception):
        factory = item._request.getfixturevalue("tmp_path_factory")
        return Path(factory.getbasetemp())
    with contextlib.suppress(Exception):
        return Path(item.config._tmp_path_factory.getbasetemp())
    return None


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item) -> Any:
    outcome = yield
    report: pytest.TestReport = outcome.get_result()
    if not _STATE.get("active") or item.nodeid != _STATE.get("nodeid"):
        return
    _STATE["reports"][report.when] = report
    if report.when == "setup" and report.failed:
        _write(_record(), "setup-failed")
        return
    if report.when == "call":
        _STATE["basetemp"] = _basetemp(item)
        return
    if report.when != "teardown":
        return
    record = _record()
    basetemp = _STATE.get("basetemp")
    if basetemp is not None:
        post_hoc = _guard(
            "post_hoc",
            lambda: _database_observations(basetemp, int(_STATE["setup_wall"]) - 2_000_000_000),
        )
        if post_hoc:
            record["post_hoc"] = post_hoc

        def stderr_tail() -> str | None:
            for path in _recent_files(basetemp, 0):
                if path.name == "daemon.stderr.log":
                    return _short(
                        path.read_text(encoding="utf-8", errors="replace")[-_TEXT_CAP:], _TEXT_CAP
                    )
            return None

        tail = _guard("stderr_tail", stderr_tail)
        if tail:
            record["daemon_stderr_tail"] = tail
    if _STATE.get("probe_errors"):
        record["probe_errors"] = _STATE["probe_errors"]
    _STATE["active"] = False
    _write(record, "teardown")
