"""The safe-transition engine and final-condition verification (§5, §7).

On the first entry to protecting, the engine fixes its deadline —
``entered_at_ns + safe_transition.max_duration_ms`` of monotonic time — and
runs the commissioned transition: the ordered safe actions, each dispatched
under ``min(action timeout, remaining protection)`` so nothing outruns the
protective budget, then verification, which polls the bench signals named by
the ``verify`` conditions until the whole conjunction holds CONTINUOUSLY for
``stable_for_ms`` within the budget. Later entries append reasons only: the
deadline is never extended and the transition is never restarted, exactly as
the execution contract demands.

Safe actions are the policy's own protective authority, admitted with the
policy at commissioning time and carrying literal arguments; they are
dispatched without a re-evaluation against the body's allow rules, because a
rule mismatch must not be able to suppress the commissioned protective
response. A failed, unknown or RAISING safe action is recorded (a dispatch
that raises or returns a malformed object is an internal error), and the
remaining non-conflicting actions are still attempted within the remaining
budget.

Verification truth: a conjunction that cannot be observed stable within the
budget yields ``unknown``, never ``verified`` — a missing, stale, wrong-unit,
error-unknown or RAISING read (a read that raises or returns a malformed
object is a failed read) invalidates its condition and resets the stability
window. This module never decides the terminal outcome; mapping body outcome
plus safe state onto the terminal truth table is the coordinator's single
§5 function.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from benchweave.control.clocking import MonotonicClock, WallClock
from benchweave.control.policy import SignalValue, evaluate_conditions
from benchweave.host.plugin import DevicePlugin
from benchweave.host.types import (
    OperationRequest,
    OperationStatus,
    OperationVerb,
    Quality,
    Reading,
)

_LOG = logging.getLogger(__name__)

SAFE_VERIFIED = "verified"
SAFE_UNKNOWN = "unknown"

#: The closed status vocabulary an action record may carry — derived from
#: the enum, so the vocabulary cannot drift from it. A plugin whose claimed
#: status string falls outside it is recorded as a plain ``error``: the run
#: record's reasons must never carry a plugin object's nondeterministic
#: text (a memory address) — reasons are record evidence (issue #506,
#: second fold).
_STATUS_TEXTS = frozenset(member.value for member in OperationStatus)

_DEFAULT_POLL_MS = 10


def bench_poll_ns(bench: dict[str, Any]) -> int:
    """The bench's fastest declared signal poll period, as nanoseconds.

    One derivation for every consumer — the run monitor's tick budget, the
    coordinator's sliced waits and the verifier's stability sampling — so
    the cadence can never drift between them: the minimum declared
    ``poll_ms`` over the bench's signals, floored at the 10 ms default when
    no signal declares one.
    """
    polls = [
        int(signal["poll_ms"])
        for signal in bench["signals"]
        if isinstance(signal.get("poll_ms"), int)
    ]
    return max(1, min(polls, default=_DEFAULT_POLL_MS)) * 1_000_000


@dataclass(frozen=True)
class ProtectionResult:
    """One protective transition's truth: safe state, reasons, actions.

    ``safe_state`` is ``verified`` only when the verify conjunction was
    observed continuously stable inside the fixed budget; ``reasons``
    accumulates every entry reason (faults escalate, never reset) plus safe
    -action failure notes; ``actions`` records each attempted safe action
    with its outcome. ``entered_at_ns`` / ``deadline_ns`` carry the captured
    first-entry timing so callers can value-assert that the deadline was
    fixed once.
    """

    safe_state: str
    reasons: list[str]
    actions: list[dict[str, Any]]
    entered_at_ns: int
    deadline_ns: int


def _parse_wall(text: Any) -> datetime | None:
    """Parse an ISO-8601 wall timestamp, treating a naive value as UTC."""
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment


def _nonnegative_float(value: Any) -> float | None:
    """A finite nonnegative number, or None when absent/unknown."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return float(value)
    return None


def read_signal_values(
    plugins: dict[str, DevicePlugin],
    bench: dict[str, Any],
    *,
    deadline_ns: int,
    wall_now: str | Callable[[], str],
) -> dict[str, SignalValue]:
    """Build one bench-signal snapshot from fresh plugin parameter reads.

    Each bench signal's ``parameter`` source is read through the bound
    plugin (a non-state-changing observation, so no allow rule applies).
    Freshness is decided HERE, where the snapshot is built: the reading's
    effective age is the OLDER of the host-computed age (measured from the
    reading's own ``observed_at`` stamp) and the device-reported buffer age
    (the OTDP Reading's ``age_ms``) — host receive time alone cannot
    refresh an old device buffer. A ``observed_at`` stamped in the future
    is physically impossible timing: unknown timing cannot satisfy a
    finite ``max_age_ms``, so the signal is INVALID, never maximally
    fresh. A missing device, failed or RAISING read, non-numeric value, bad
    quality or lapsed freshness marks the signal invalid, which makes its
    conditions INVALID downstream. Live callers pass a clock callback, sampled
    after each dispatch; a fixed timestamp represents an already known receipt
    time for deterministic callers.
    """
    snapshot: dict[str, SignalValue] = {}
    for signal in bench["signals"]:
        signal_id = str(signal["id"])
        source = signal.get("source", {})
        plugin = plugins.get(str(source.get("device_id")))
        reading: Reading | None = None
        if plugin is not None and source.get("kind") == "parameter":
            request = OperationRequest.read(
                f"signal:{signal_id}", parameter=str(source.get("parameter"))
            )
            try:
                result = plugin.dispatch(request, deadline_ns=deadline_ns)
                if result.status is OperationStatus.OK and isinstance(result.data, Reading):
                    # Rebuild a PLAIN Reading inside the region (the second
                    # fold's shape 2): touching every field here means a
                    # hostile subclass can raise only where a raise is a
                    # failed read, and the derivation below only ever sees
                    # the plain class's own attributes.
                    data = result.data
                    reading = Reading(
                        parameter=data.parameter,
                        value=data.value,
                        unit=data.unit,
                        observed_at=data.observed_at,
                        age_ms=data.age_ms,
                        quality=data.quality,
                        source=data.source,
                    )
            except Exception:
                # A raising, malformed-returning or hostile-subclass read
                # is a failed read (issue #506, the :143 half; the fold
                # waves moved the result check and the Reading rebuild
                # INSIDE the region): the reading stays None, the signal
                # is invalid downstream, and the poll loop continues —
                # one derivation covering the verify loop's reads and the
                # monitor tick's. Exception-width like run_body: a
                # BaseException still propagates to the coordinator's
                # protection belt.
                reading = None
        now = _parse_wall(wall_now() if callable(wall_now) else wall_now)
        value: float | None = None
        unit: str | None = None
        age_ms = 0
        valid = False
        if reading is not None and now is not None:
            unit = reading.unit if isinstance(reading.unit, str) else None
            observed = _parse_wall(reading.observed_at)
            computed_ms: int | None = None
            if observed is not None:
                elapsed_ms = int((now - observed).total_seconds() * 1000.0)
                # A future-stamped observed_at is impossible timing (§4):
                # the age is unknown, not zero — the signal is INVALID.
                computed_ms = elapsed_ms if observed <= now else None
            if computed_ms is not None:
                # Effective age: the older of the host-computed age and the
                # device-reported buffer age.
                age_ms = max(computed_ms, int(reading.age_ms))
                raw = reading.value
                if (
                    isinstance(raw, (int, float))
                    and not isinstance(raw, bool)
                    and reading.quality is Quality.VALID
                    and age_ms <= int(signal["max_age_ms"])
                ):
                    valid = True
                    value = float(raw)
        error = signal.get("absolute_error")
        snapshot[signal_id] = SignalValue(
            signal_id=signal_id,
            value=value if value is not None else 0.0,
            unit=unit if unit is not None else "",
            age_ms=age_ms,
            valid=valid,
            absolute_error=_nonnegative_float(error),
        )
    return snapshot


class ProtectionEngine:
    """Runs the commissioned safe transition under a fixed budget."""

    def __init__(
        self,
        plugins: dict[str, DevicePlugin],
        policy: dict[str, Any],
        bench: dict[str, Any],
        clock: MonotonicClock,
        wall: WallClock,
    ) -> None:
        self._plugins = plugins
        self._policy = policy
        self._bench = bench
        self._clock = clock
        self._wall = wall
        self._reasons: list[str] = []
        self._actions: list[dict[str, Any]] = []
        self._entered_at_ns: int | None = None
        self._deadline_ns: int | None = None
        self._standing: str | None = None
        self._in_transition = False

    @property
    def entered(self) -> bool:
        """True once the first entry fixed the protection deadline."""
        return self._entered_at_ns is not None

    @property
    def protection_deadline_ns(self) -> int | None:
        """The first-entry deadline; ``None`` before the first entry."""
        return self._deadline_ns

    def _fixed_deadline(self) -> int:
        """The captured deadline, narrowed (only called after the first entry)."""
        if self._deadline_ns is None:
            # An explicit raise, not an assert: this invariant guards the
            # safety engine and must survive python -O.
            raise RuntimeError("protection invariant violated: no captured deadline")
        return self._deadline_ns

    def enter(self, reasons: list[str], entered_at_ns: int) -> ProtectionResult:
        """Enter protecting; run the transition on the first entry only.

        The first call fixes ``deadline_ns = entered_at_ns +
        safe_transition.max_duration_ms`` and executes the ordered safe
        actions followed by verification. Any later call — whether the
        transition is still running (a fault observed mid-verify) or already
        complete — only appends its reasons and returns the standing state;
        the deadline is never extended and the transition never restarts.
        """
        for reason in reasons:
            if reason not in self._reasons:
                self._reasons.append(reason)
        if self.entered:
            return self._snapshot_result()
        self._entered_at_ns = entered_at_ns
        transition = self._policy["safe_transition"]
        self._deadline_ns = entered_at_ns + int(transition["max_duration_ms"]) * 1_000_000
        self._in_transition = True
        try:
            self._recover_plugins()
            self._dispatch_actions(transition)
            safe_state = self._verify(transition)
        finally:
            self._in_transition = False
        self._standing = safe_state
        return self._snapshot_result()

    def _snapshot_result(self) -> ProtectionResult:
        if self._entered_at_ns is None or self._deadline_ns is None:
            # An explicit raise, not an assert: this invariant guards the
            # safety engine and must survive python -O.
            raise RuntimeError("protection invariant violated: snapshot before first entry")
        return ProtectionResult(
            safe_state=self._standing if self._standing is not None else SAFE_UNKNOWN,
            reasons=list(self._reasons),
            actions=[dict(action) for action in self._actions],
            entered_at_ns=self._entered_at_ns,
            deadline_ns=self._deadline_ns,
        )

    def _recover_plugins(self) -> None:
        """Give a poisoned plugin one bounded chance to reopen for protection.

        Only the transition's own needs are served here: the expired
        operation is never replayed, and a plugin that cannot prove
        quiescence and exclusive ownership stays unusable. A recovery
        failure is never a confirmation -- the actions and the verify
        then fail closed to ``unknown`` (issue #613 row 2).
        """
        deadline_ns = self._fixed_deadline()
        seen: set[int] = set()
        for device_id, plugin in self._plugins.items():
            if id(plugin) in seen:
                continue
            seen.add(id(plugin))
            recover = getattr(plugin, "recover_for_protection", None)
            if not callable(recover):
                continue
            try:
                recover(deadline_ns=deadline_ns)
            except Exception as exc:
                # A raising recovery is not a confirmation; the plugin's
                # own dispatch posture decides (it stays poisoned).
                _LOG.warning(
                    "protection recovery failed device=%s: %s: %s",
                    device_id,
                    type(exc).__name__,
                    exc,
                )

    def _dispatch_actions(self, transition: dict[str, Any]) -> None:
        """Attempt the ordered safe actions within the remaining budget."""
        protection_deadline = self._fixed_deadline()
        for action in transition.get("actions", []):
            action_id = str(action["id"])
            now = self._clock.now_ns()
            timeout_ns = int(action["timeout_ms"]) * 1_000_000
            deadline_ns = min(now + timeout_ns, protection_deadline)
            record: dict[str, Any] = {
                "id": action_id,
                "device_id": str(action["device_id"]),
                "deadline_ns": deadline_ns,
                "status": "error",
                "error": None,
            }
            plugin = self._plugins.get(str(action["device_id"]))
            request = self._safe_action_request(action)
            if plugin is None or request is None:
                record["error"] = "unknown_device" if plugin is None else "unsupported_kind"
            else:
                try:
                    result = plugin.dispatch(request, deadline_ns=deadline_ns)
                    # str() coerces INSIDE the region (the second fold's
                    # shape 1) so the loop's post-region ``!= "ok"``
                    # comparison can never touch a plugin object — a
                    # comparison-hostile status value would raise there,
                    # outside containment. The vocabulary check then keeps
                    # the recorded status assertable evidence: a claimed
                    # status outside the enum's texts is a plain ``error``.
                    status_text = str(result.status.value)
                    record["status"] = status_text if status_text in _STATUS_TEXTS else "error"
                    if result.status is not OperationStatus.OK and result.error is not None:
                        record["error"] = f"{result.error.code.value}: {result.error.message}"
                except Exception as exc:
                    # run_body's L2-F1(c) family, protection-local (issue
                    # #506, the :286 half; the fold wave moved the result
                    # processing INSIDE the region — a dispatch that raises
                    # OR returns a malformed object is recorded as an
                    # internal error): the initialised ``status: "error"``
                    # stands, the loop CONTINUES to the remaining safe
                    # actions, and the reason-append below fires unchanged.
                    # Exception-width like run_body: a BaseException still
                    # propagates to the coordinator's protection belt.
                    record["error"] = f"INTERNAL_ERROR: {type(exc).__name__}: {exc}"
            self._actions.append(record)
            if record["status"] != "ok":
                self._append_reason(f"safe_action {action_id}: {record['status']}")

    def _safe_action_request(self, action: dict[str, Any]) -> OperationRequest | None:
        """Build the typed request for one declared safe action."""
        operation_id = f"protect:{action['id']}"
        kind = action.get("kind")
        if kind == "invoke":
            return OperationRequest(
                operation_id=operation_id,
                verb=OperationVerb.INVOKE,
                arguments={
                    "action_id": str(action["action_id"]),
                    "input": dict(action["input"]),
                },
            )
        if kind == "write":
            return OperationRequest.write(
                operation_id,
                parameter=str(action["parameter"]),
                value=action["value"],
            )
        return None

    def _append_reason(self, reason: str) -> None:
        if reason not in self._reasons:
            self._reasons.append(reason)

    def _verify(self, transition: dict[str, Any]) -> str:
        """Poll the verify conjunction until continuously stable or budget end.

        ``stable_for_ms`` means HELD continuously, observed at the bench's
        declared poll cadence — never two clean endpoints with a blind wait
        between them. Every wait, clean or dirty, is sliced to at most one
        poll period (clamped to the stability remainder and the remaining
        budget), so a transient excursion at any poll inside the window
        resets it; ``verified`` requires ``stable_for_ms`` of unbroken
        clean polls within the fixed protection budget, else ``unknown``.
        """
        verify = list(transition.get("verify", []))
        stable_ns = int(transition.get("stable_for_ms", 0)) * 1_000_000
        poll_ns = bench_poll_ns(self._bench)
        protection_deadline = self._fixed_deadline()
        stable_since: int | None = None
        while True:
            now = self._clock.now_ns()
            remaining = protection_deadline - now
            if remaining <= 0:
                return SAFE_UNKNOWN
            snapshot = read_signal_values(
                self._plugins,
                self._bench,
                deadline_ns=protection_deadline,
                wall_now=self._wall.now_iso,
            )
            violations = evaluate_conditions({"continuous_conditions": verify}, snapshot)
            if not violations:
                if stable_since is None:
                    stable_since = now
                held_ns = now - stable_since
                if held_ns >= stable_ns:
                    return SAFE_VERIFIED
                # Sample the conjunction again after at most one poll
                # period: the window is proven by unbroken clean polls,
                # never by waiting through it blind.
                self._clock.wait_ns(min(poll_ns, stable_ns - held_ns, remaining))
            else:
                stable_since = None
                self._clock.wait_ns(min(poll_ns, remaining))
