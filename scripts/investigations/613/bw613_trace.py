"""Issue #613 (ADR 0613) child-process tracer: the cross-process timeline of
the lifecycle row's daemon and its two stop CLIs.

author: Stephen Eaton

``sitecustomize`` (beside this file) arms it in a child started as
``python -m benchweave ...`` when ``BW613_TRACE_DIR`` names a directory. The
parent pytest process and every other child stay untraced.

The tracer wraps a small set of supervision functions in each child and
appends one JSON line per call to ``BW613_TRACE_DIR/trace-<role>-<pid>.jsonl``.
Wrapping happens the moment a target module finishes executing, so a later
``from x import name`` in a sibling module binds the wrapped name. Each line
carries ``w`` (``time.time_ns()``), the one base shared across processes.

The two observations the lifecycle row needs are here and nowhere else:

- ``hold_probe`` — every ``daemon_holds()`` call with its entry and exit
  times and its answer. The probe takes the very lock it tests, so two
  overlapping probe intervals from two processes mean one of them answered
  ``held`` because of the other.
- ``identity`` — the identity verdict each CLI reached, with the pidfile pid
  and the hold body it compared against.

No product file changes. A wrapper that raises is a probe defect, so every
hook is contained: the observed call runs exactly as it would unwrapped.
"""

from __future__ import annotations

import contextlib
import functools
import importlib.abc
import importlib.machinery
import json
import os
import sys
import time
from typing import Any

_ARMED = False
_WRITER: Any = None


class _Writer:
    def __init__(self, path: str, role: str) -> None:
        self._path = path
        self._role = role
        self._fd: int | None = None

    def write(self, event: str, **fields: Any) -> None:
        if self._fd is None:
            self._fd = os.open(
                self._path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_CLOEXEC, 0o600
            )
        row = {"w": time.time_ns(), "pid": os.getpid(), "role": self._role, "ev": event}
        row.update(fields)
        os.write(self._fd, (json.dumps(row, sort_keys=True, default=str) + "\n").encode("utf-8"))


def _short(text: Any, cap: int = 200) -> str:
    value = str(text)
    return value if len(value) <= cap else value[: cap - 1] + "…"


def _wrap(
    owner: Any,
    name: str,
    after: Any = None,
    before: Any = None,
) -> None:
    """Wrap ``owner.name``; ``after(event, args, kwargs, result_or_None)`` runs
    on return and on raise (``event["raised"]`` is set on raise)."""
    original = getattr(owner, name)
    if getattr(original, "_bw613_wrapped", False):
        return

    @functools.wraps(original)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        writer = _WRITER
        if writer is None:
            return original(*args, **kwargs)
        event: dict[str, Any] = {"t_in": time.time_ns()}
        # Every hook is contained: the probe never breaks the call it observes.
        if before is not None:
            with contextlib.suppress(Exception):
                before(writer, event, args, kwargs)
        try:
            result = original(*args, **kwargs)
        except BaseException as exc:
            event["t_out"] = time.time_ns()
            event["raised"] = _short(f"{type(exc).__name__}: {exc}", 400)
            if after is not None:
                with contextlib.suppress(Exception):
                    after(writer, event, args, kwargs, None)
            raise
        event["t_out"] = time.time_ns()
        if after is not None:
            with contextlib.suppress(Exception):
                after(writer, event, args, kwargs, result)
        return result

    wrapper._bw613_wrapped = True  # type: ignore[attr-defined]
    setattr(owner, name, wrapper)


# --- hooks -----------------------------------------------------------------------


def _hold_acquire(w: _Writer, e: dict[str, Any], a: tuple[Any, ...], _: Any, __: None) -> None:
    w.write(
        "hold_acquire",
        label=str(getattr(a[0], "_label", "?")),
        t_in=e["t_in"],
        raised=e.get("raised"),
    )


def _hold_release(w: _Writer, e: dict[str, Any], _: Any, __: Any, ___: None) -> None:
    w.write("hold_release", t_in=e["t_in"])


def _hold_probe(w: _Writer, e: dict[str, Any], a: tuple[Any, ...], _: Any, result: Any) -> None:
    w.write(
        "hold_probe",
        held=bool(result),
        t_in=e["t_in"],
        db=str(a[0]).rsplit("/", 1)[-1],
        raised=e.get("raised"),
    )


def _identity(w: _Writer, e: dict[str, Any], _: Any, __: Any, result: Any) -> None:
    holder = getattr(result, "holder", None) or {}
    w.write(
        "identity",
        verdict=str(getattr(result, "verdict", "?")),
        pid=getattr(result, "pid", None),
        holder_pid=holder.get("pid"),
        holder_label=str(holder.get("label", ""))[:24],
        detail=_short(getattr(result, "detail", ""), 160),
        t_in=e["t_in"],
    )


def _stop_request(w: _Writer, e: dict[str, Any], _: Any, kw: dict[str, Any], __: None) -> None:
    w.write(
        "stop_request",
        mode=str(kw.get("mode")),
        target_pid=kw.get("target_pid"),
        raised=e.get("raised"),
        t_in=e["t_in"],
    )


def _stop_file_write(w: _Writer, e: dict[str, Any], a: tuple[Any, ...], _: Any, __: None) -> None:
    payload = a[1] if len(a) > 1 else {}
    if not isinstance(payload, dict) or not str(a[0]).endswith(".stop"):
        return
    w.write(
        "stop_file_write",
        status=payload.get("status"),
        mode=payload.get("mode"),
        n_run_ids=len(payload.get("run_ids") or []),
        raised=e.get("raised"),
        t_in=e["t_in"],
    )


_LAST_VERDICT: dict[int, tuple[Any, ...]] = {}


def _stop_file_read(w: _Writer, e: dict[str, Any], _: Any, __: Any, result: Any) -> None:
    if not isinstance(result, dict) or "status" not in result:
        return
    key = (
        result.get("status"),
        result.get("mode"),
        len(result.get("run_ids") or []),
        len(result.get("terminal_observed") or []),
        bool(result.get("protective_cancel")),
        bool(result.get("deadline_exceeded")),
    )
    if _LAST_VERDICT.get(os.getpid()) == key:
        return
    _LAST_VERDICT[os.getpid()] = key
    w.write(
        "stop_verdict_seen",
        status=key[0],
        mode=key[1],
        n_run_ids=key[2],
        n_terminal=key[3],
        cancel=key[4],
        deadline_exceeded=key[5],
    )


def _pidfile(w: _Writer, e: dict[str, Any], a: tuple[Any, ...], _: Any, __: None) -> None:
    w.write("pidfile_write", pid=os.getpid(), db=str(a[0]).rsplit("/", 1)[-1])


def _pidfile_removed(w: _Writer, e: dict[str, Any], a: tuple[Any, ...], _: Any, __: None) -> None:
    w.write("pidfile_removed", t_in=e["t_in"], db=str(a[0]).rsplit("/", 1)[-1])


def _journal(w: _Writer, e: dict[str, Any], a: tuple[Any, ...], _: Any, __: None) -> None:
    w.write("journal", event=str(a[1]) if len(a) > 1 else "?")


def _cli_stop_before(w: _Writer, e: dict[str, Any], a: tuple[Any, ...], kw: dict[str, Any]) -> None:
    w.write("cli_stop_enter", protective=bool(kw.get("protective", False)), t_in=e["t_in"])


def _cli_stop_after(w: _Writer, e: dict[str, Any], _: Any, __: Any, result: Any) -> None:
    if isinstance(result, dict):
        w.write(
            "cli_stop_exit",
            stopped=result.get("stopped"),
            status=str(result.get("status")),
            mode=result.get("mode"),
            note=bool(result.get("note")),
        )
        return
    w.write("cli_stop_exit", raised=_short(e.get("raised", ""), 400))


def _poll_once(w: _Writer, e: dict[str, Any], _: Any, __: Any, result: Any) -> None:
    if result is not None:
        w.write("poll_scheduled_decision", t_in=e["t_in"])


def _decision_before(w: _Writer, e: dict[str, Any], _: Any, kw: dict[str, Any]) -> None:
    w.write("decision_enter", trigger=str(kw.get("trigger")), t_in=e["t_in"])


def _decide_before(w: _Writer, e: dict[str, Any], a: tuple[Any, ...], _: Any) -> None:
    window = a[3] if len(a) > 3 else None
    w.write(
        "decide",
        mode=str(a[2]) if len(a) > 2 else "?",
        trigger=str(a[4]) if len(a) > 4 else "?",
        live=len(getattr(window, "live_runs", []) or []),
        t_in=e["t_in"],
    )


def _verdict_write(w: _Writer, e: dict[str, Any], a: tuple[Any, ...], _: Any, __: None) -> None:
    verdict = a[1] if len(a) > 1 else {}
    if isinstance(verdict, dict):
        w.write(
            "verdict_write",
            status=verdict.get("status"),
            mode=verdict.get("mode"),
            n_run_ids=len(verdict.get("run_ids") or []),
            n_terminal=len(verdict.get("terminal_observed") or []),
            cancel=bool(verdict.get("protective_cancel")),
            t_in=e["t_in"],
        )


def _graceful_exit(w: _Writer, e: dict[str, Any], _: Any, __: Any) -> None:
    w.write("graceful_exit", t_in=e["t_in"])


def _probe_value(key: str) -> str | None:
    """One ``key=value`` from ``BW613_PROBE`` (``k=v,k=v``), or ``None``."""
    for item in os.environ.get("BW613_PROBE", "").split(","):
        name, _, value = item.strip().partition("=")
        if name.strip() == key:
            return value.strip() or "1"
    return None


def _install_flock_trace(hold: Any) -> None:
    """Time the lock itself. ``flock_acquired`` to ``flock_released`` is the
    exact interval a process holds the store hold, and a ``flock_busy`` after
    the daemon's release is a probe that read ``held`` because of another
    prober: the collision the lifecycle row's signature needs."""

    def install(fcntl: Any) -> None:
        original = fcntl.flock
        if getattr(original, "_bw613_traced", False):
            return

        @functools.wraps(original)
        def flock(fd: int, operation: int) -> None:
            writer = _WRITER
            acquiring = writer is not None and bool(operation & (fcntl.LOCK_EX | fcntl.LOCK_SH))
            if acquiring:
                writer.write("flock_try", fd=fd, t_in=time.time_ns())
            try:
                original(fd, operation)
            except OSError as exc:
                if acquiring:
                    writer.write("flock_busy", fd=fd, error=type(exc).__name__)
                raise
            if writer is not None:
                writer.write("flock_acquired" if acquiring else "flock_released", fd=fd)

        flock._bw613_traced = True  # type: ignore[attr-defined]
        fcntl.flock = flock

    try:
        import fcntl as _fcntl

        install(_fcntl)
    except Exception as exc:  # a probe defect never breaks the child
        if _WRITER is not None:
            _WRITER.write("probe_install_failed", module="fcntl", error=_short(exc, 300))


def _unlock_stall(hold: Any) -> None:
    """``row3_probe_stall_ms``: stretch the REAL hold probe's critical
    section. ``daemon_holds`` has the lock when it calls ``_unlock``; the
    unlock is delayed by that long, only for that caller. Nothing else in
    the stop path changes, so the two CLIs still race each other for real."""
    stall_ms = _probe_value("row3_probe_stall_ms")
    if not stall_ms:
        return
    delay = float(stall_ms) / 1000
    original = hold._unlock

    @functools.wraps(original)
    def unlock(fd: int) -> None:
        # The probe is the only caller that releases a lock it took a
        # moment ago in the same function; the daemon's own release comes
        # from StoreHold.release.
        if sys._getframe(1).f_code.co_name == "daemon_holds":
            if _WRITER is not None:
                _WRITER.write("probe_row3_probe_stall_begin", ms=stall_ms)
            time.sleep(delay)
            if _WRITER is not None:
                _WRITER.write("probe_row3_probe_stall_end")
        original(fd)

    hold._unlock = unlock
    if _WRITER is not None:
        _WRITER.write("probe_row3_armed", ms=stall_ms)


def _install(module_name: str, module: Any) -> None:
    if module_name == "benchweave.state.hold":
        _wrap(module.StoreHold, "acquire", _hold_acquire)
        _wrap(module.StoreHold, "release", _hold_release)
        _wrap(module, "daemon_holds", _hold_probe)
        _install_flock_trace(module)
        _unlock_stall(module)
    elif module_name == "benchweave.supervision":
        _wrap(module, "verify_gateway_identity", _identity)
        _wrap(module, "write_stop_request", _stop_request)
        _wrap(module, "atomic_write_json", _stop_file_write)
        _wrap(module, "read_stop_file", _stop_file_read)
        _wrap(module, "write_pidfile", _pidfile)
        _wrap(module, "remove_pidfile", _pidfile_removed)
        _wrap(module, "journal_append", _journal)
    elif module_name == "benchweave.cli.lifecycle":
        _wrap(module, "stop", _cli_stop_after, _cli_stop_before)
    elif module_name == "benchweave.interfaces.supervision":
        surface = module.SupervisionSurface
        _wrap(surface, "poll_once", _poll_once)
        _wrap(surface, "_run_decision", None, _decision_before)
        _wrap(surface, "_decide", None, _decide_before)
        _wrap(surface, "_write_verdict", _verdict_write)
        _wrap(surface, "_graceful_exit", None, _graceful_exit)


_TARGETS = frozenset(
    {
        "benchweave.state.hold",
        "benchweave.supervision",
        "benchweave.cli.lifecycle",
        "benchweave.interfaces.supervision",
    }
)


class _Finder(importlib.abc.MetaPathFinder):
    """Find a target module with the finders below this one, then run
    ``_install`` the moment its body has executed."""

    def find_spec(
        self, fullname: str, path: Any = None, target: Any = None
    ) -> importlib.machinery.ModuleSpec | None:
        if fullname not in _TARGETS:
            return None
        for finder in sys.meta_path:
            if finder is self:
                continue
            find = getattr(finder, "find_spec", None)
            if find is None:
                continue
            spec = find(fullname, path, target)
            if spec is not None:
                break
        else:
            return None
        loader = spec.loader
        if loader is None:
            return spec
        original_exec = loader.exec_module

        @functools.wraps(original_exec)
        def exec_module(module: Any, _name: str = fullname) -> None:
            original_exec(module)
            if _WRITER is not None:
                try:
                    _install(_name, module)
                except Exception as exc:  # a probe defect never breaks the child
                    _WRITER.write("probe_install_failed", module=_name, error=_short(exc, 300))

        loader.exec_module = exec_module  # type: ignore[method-assign]
        return spec


def arm() -> None:
    """Trace this process. Idempotent; a no-op without ``BW613_TRACE_DIR``."""
    global _ARMED, _WRITER
    if _ARMED or _WRITER is not None:
        return
    _ARMED = True
    trace_dir = os.environ.get("BW613_TRACE_DIR")
    # ``python -m x`` leaves no ``-m`` in sys.argv; the original command line has it.
    argv = (getattr(sys, "orig_argv", None) or sys.argv)[1:]
    if not trace_dir or len(argv) < 3 or argv[0] != "-m" or not argv[1].startswith("benchweave"):
        return
    verb = argv[2] if len(argv) > 2 else ""
    role = "daemon" if verb == "serve" else "cli"
    os.makedirs(trace_dir, exist_ok=True)
    _WRITER = _Writer(os.path.join(trace_dir, f"trace-{role}-{os.getpid()}.jsonl"), role)
    _WRITER.write(
        "arm",
        argv=argv[1:3],
        protective="--protective" in argv,
        parent_pid=os.getppid(),
    )
    # ``row3_delay_cli=<plain|protective>:<ms>``: one of the two stop CLIs
    # starts this late, which selects which request the daemon sees first.
    # The supervision behaviour stays the real one.
    delay_spec = _probe_value("row3_delay_cli")
    if role == "cli" and delay_spec:
        which, _, milliseconds = delay_spec.partition(":")
        is_protective = "--protective" in argv
        if which in ("plain", "protective") and which == (
            "protective" if is_protective else "plain"
        ):
            _WRITER.write("probe_row3_cli_delay_begin", ms=milliseconds)
            time.sleep(float(milliseconds) / 1000)
            _WRITER.write("probe_row3_cli_delay_end")
    for name in sorted(_TARGETS):
        module = sys.modules.get(name)
        if module is not None:
            _install(name, module)
    sys.meta_path.insert(0, _Finder())
