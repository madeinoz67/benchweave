# src/benchweave/qualification.py
"""Protective-path responsiveness qualification (CR-48, issue #228).

Qualification of a published instrument plugin includes MEASURED dispatch
and verify responsiveness under a documented load and protective timing
budget. In-process, the asyncio deadline detects but cannot interrupt a
blocking adapter — a synchronous call inside the adapter parks the bridge's
loop thread, so the timeout callback cannot run until the adapter returns.
Qualification evidence is therefore the publishable control: an adapter
that blocks its bridge runner beyond the protective budget records a
qualification FAILURE here, never a pass.

What is measured. Two legs of the protective path, each a dispatch with a
deadline set at the protective budget:

* ``dispatch`` — a protective action (an output-off write by default);
* ``verify`` — the read that confirms the bench signal afterwards.

Each sample runs the dispatch on a worker thread and observes it for
``budget + observation slack``. A dispatch that returns inside that window
is recorded with its measured latency; one that has not returned when the
harness looks, at the end of the window, is recorded as UNRETURNED — the
latency is unknown beyond "longer than the window", and the record says so
rather than inventing a figure. The first unreturned sample ends its leg:
one is decisive.

What that classification does not guarantee. The look is made by the
harness's own thread, and on a loaded host that thread can run late. A
dispatch that returns between the window's end and the late look is
recorded with its true figure as RETURNED LATE, not as unreturned. The leg
fails either way and the figure is honest, so the VERDICT never depends on
it; only the bucket does. Do not read ``unreturned_samples == 0`` as "every
dispatch was back inside the window": read ``over_budget_samples`` for the
verdict.

Under load. The load is documented in the record: CPU-bound worker threads
contending for the interpreter. It is a MODEL of in-process contention, not
a measurement of a real bench, and it is not calibrated against one. What
it does not reproduce: device I/O wait and scheduler starvation. What it
does reproduce is large and measurable: on the slice's build host a
sub-millisecond fixture adapter measured up to about 50 ms per dispatch
under two such workers (thread hand-offs against the interpreter's switch
interval). So the profile (worker count, sample count) travels with every
measurement: a figure is never read without its conditions, and a budget
for a leg expected to pass must sit far above that figure.

What a pass requires. Every sample of both legs returns inside its budget
with an ``ok`` status. A late return, an unreturned dispatch, or a non-ok
status fails the leg, and a failed leg fails the qualification.

The record. :func:`validate_qualification_record` refuses a record whose
outcome its measurements do not support: a ``pass`` without the
``protective_responsiveness`` block (``responsiveness_absent``), with a
malformed block (``responsiveness_invalid``), or with any failing
measurement (``responsiveness_lying_pass``). The measurement is REQUIRED
for a new record to pass (design record §6, D11). An honest ``failure``
record validates with or without measurements. Historical records are not
this validator's subject: they keep the evidence they disclosed.

This is evidence about responsiveness, not about intent. A responsive
adapter can still be a malicious one; what admission verifies is unchanged
(CR-13 held, Q12) — the detection gap is compensated by publishing-process
controls, never by admission semantics.

author: Stephen Eaton
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from benchweave.host.types import OperationRequest, OperationResult, OperationStatus

#: The record's type name. It identifies the format; the format carries no
#: version literal on purpose — the tree's executable-version-literal gate
#: is zero-mode, and a version with no machine authority to derive from is
#: exactly the literal it refuses. ``record_type`` plus
#: :func:`validate_qualification_record` (the refusing reader) identify it.
RECORD_TYPE = "instrument-qualification"
#: The record field that carries the measurement — required for a pass.
RESPONSIVENESS_FIELD = "protective_responsiveness"
LOAD_KIND = "cpu-bound-thread-contention"
LEGS: tuple[str, ...] = ("dispatch", "verify")
OUTCOMES: tuple[str, ...] = ("pass", "failure")

#: The default protective probes. A protective action is an output-off
#: write; verification reads the same signal back. A descriptor with other
#: signal names overrides both through the qualification call.
DEFAULT_DISPATCH_PROBE = OperationRequest.write(
    "qualification-dispatch", parameter="output_enabled", value=False
)
DEFAULT_VERIFY_PROBE = OperationRequest.read("qualification-verify", parameter="output_enabled")

#: How long to wait, after measuring, for dispatches that did not return —
#: so the caller can close the plugin without a dispatch still in flight.
#: An adapter that never returns leaves its worker as a daemon thread: the
#: bridge cannot interrupt it, and neither can this harness.
DEFAULT_DRAIN_TIMEOUT_S = 5.0


class QualificationRecordRejected(ValueError):
    """A qualification record was refused; ``reason`` names the refusing rule.

    This is evidence about responsiveness, not admission semantics (CR-13
    held, Q12): what admission verifies is unchanged, and a plugin's intent
    is compensated by publishing-process controls, never by this check.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class DispatchSurface(Protocol):
    """What the harness drives: the host dispatch seam every plugin exposes."""

    def dispatch(self, request: OperationRequest, *, deadline_ns: int) -> OperationResult: ...


@dataclass(frozen=True)
class ProtectiveBudget:
    """The protective timing budget, in nanoseconds of monotonic time.

    Commissioned per bench from qualification evidence (A02); the harness
    never derives it. Each leg's dispatch carries its budget as the
    deadline.
    """

    dispatch_ns: int
    verify_ns: int

    def __post_init__(self) -> None:
        for name in ("dispatch_ns", "verify_ns"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer of nanoseconds")


@dataclass(frozen=True)
class LoadProfile:
    """The documented load a measurement runs under.

    ``workers`` CPU-bound threads contend for the interpreter for the whole
    measurement; ``samples`` is the dispatch count per leg (a leg ends at
    its first unreturned dispatch).
    """

    workers: int
    samples: int

    def __post_init__(self) -> None:
        if type(self.workers) is not int or self.workers < 0:
            raise ValueError("workers must be an integer >= 0")
        if type(self.samples) is not int or self.samples < 1:
            raise ValueError("samples must be an integer >= 1")


@dataclass(frozen=True)
class LegMeasurement:
    """One leg's measured responsiveness under the load.

    Every sample lands in exactly one bucket. ``over_budget_samples``
    counts the samples past the budget — a dispatch that had not returned
    when the harness looked is past it by construction, and
    ``unreturned_samples`` says how many of those had not returned at that
    look. ``non_ok_samples`` counts the samples that returned IN TIME but
    with a non-ok status, or by raising. The two buckets are disjoint, so
    ``failing_samples`` counts distinct failing samples — never the same
    dispatch twice.
    """

    leg: str
    samples: int
    budget_ns: int
    #: The worst latency observed among returned dispatches; ``None`` when
    #: no dispatch had returned by the time the harness looked.
    max_observed_ns: int | None
    over_budget_samples: int
    unreturned_samples: int
    non_ok_samples: int
    #: What was observed, per failing sample, with its figure — the record's
    #: reasons. Not part of the serialized measurement block.
    notes: tuple[str, ...] = ()

    @property
    def failing_samples(self) -> int:
        """Distinct samples that were not inside the budget with status ``ok``."""
        return self.over_budget_samples + self.non_ok_samples


@dataclass(frozen=True)
class ResponsivenessMeasurement:
    dispatch: LegMeasurement
    verify: LegMeasurement
    budget: ProtectiveBudget
    load: LoadProfile


@dataclass(frozen=True)
class QualificationRecord:
    """The qualification record: an outcome, its reasons, and the measurement."""

    plugin_id: str
    outcome: str
    reasons: tuple[str, ...]
    responsiveness: ResponsivenessMeasurement

    def to_json(self) -> dict[str, Any]:
        return {
            "record_type": RECORD_TYPE,
            "plugin_id": self.plugin_id,
            "outcome": self.outcome,
            "reasons": list(self.reasons),
            RESPONSIVENESS_FIELD: _measurement_json(self.responsiveness),
        }


def _measurement_json(measurement: ResponsivenessMeasurement) -> dict[str, Any]:
    return {
        "budget": {
            "dispatch_ns": measurement.budget.dispatch_ns,
            "verify_ns": measurement.budget.verify_ns,
        },
        "load": {
            "kind": LOAD_KIND,
            "workers": measurement.load.workers,
            "samples": measurement.load.samples,
        },
        "legs": {leg: _leg_json(getattr(measurement, leg)) for leg in LEGS},
    }


def _leg_json(leg: LegMeasurement) -> dict[str, Any]:
    return {
        "samples": leg.samples,
        "budget_ns": leg.budget_ns,
        "max_observed_ns": leg.max_observed_ns,
        "over_budget_samples": leg.over_budget_samples,
        "unreturned_samples": leg.unreturned_samples,
        "non_ok_samples": leg.non_ok_samples,
    }


class _CpuLoad:
    """``workers`` CPU-bound threads contending for the interpreter."""

    def __init__(self, workers: int) -> None:
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._spin, name=f"qualification-load-{index}", daemon=True)
            for index in range(workers)
        ]

    def _spin(self) -> None:
        while not self._stop.is_set():
            pass  # CPU-bound by design: this is the load, not busy-waiting for a condition

    def __enter__(self) -> _CpuLoad:
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join()


def _observe_dispatch(
    plugin: DispatchSurface,
    request: OperationRequest,
    *,
    deadline_ns: int,
    window_s: float,
    monotonic: Callable[[], int],
) -> tuple[int | None, OperationResult | None, str | None]:
    """Run one dispatch on a worker and observe it for ``window_s``.

    Returns ``(latency_ns, result, raised)``. ``latency_ns`` is ``None``
    when the dispatch did not return inside the window — the honest
    statement "longer than the window", never a guess. ``raised`` carries
    the exception's class and message when the dispatch raised; the
    observation is reported through the record, never silently dropped.
    """
    box: dict[str, Any] = {}

    def run() -> None:
        begin_ns = monotonic()
        try:
            box["result"] = plugin.dispatch(request, deadline_ns=deadline_ns)
        except BaseException as error:  # reported through the record, never dropped
            box["raised"] = f"{type(error).__name__}: {error}"
        box["latency_ns"] = monotonic() - begin_ns

    worker = threading.Thread(target=run, name="qualification-dispatch", daemon=True)
    worker.start()
    worker.join(window_s)
    if worker.is_alive():
        return None, None, None
    result: OperationResult | None = box.get("result")
    raised: str | None = box.get("raised")
    latency_ns: int = box["latency_ns"]
    return latency_ns, result, raised


def _measure_leg(
    plugin: DispatchSurface,
    *,
    leg: str,
    request: OperationRequest,
    budget_ns: int,
    load: LoadProfile,
    observation_slack_ns: int,
    monotonic: Callable[[], int],
) -> LegMeasurement:
    window_ns = budget_ns + observation_slack_ns
    samples = 0
    max_observed: int | None = None
    over_budget = 0
    unreturned = 0
    non_ok = 0
    notes: list[str] = []
    for _ in range(load.samples):
        deadline_ns = monotonic() + budget_ns
        latency_ns, result, raised = _observe_dispatch(
            plugin,
            request,
            deadline_ns=deadline_ns,
            window_s=window_ns / 1_000_000_000,
            monotonic=monotonic,
        )
        samples += 1
        if latency_ns is None:
            over_budget += 1  # past the budget by construction ...
            unreturned += 1  # ... and never observed to return
            notes.append(
                f"{leg}_unresponsive: blocked beyond the protective budget ({budget_ns} ns) "
                f"— the dispatch did not return within {window_ns} ns"
            )
            break  # decisive: one unreturned dispatch fails the leg
        max_observed = latency_ns if max_observed is None else max(max_observed, latency_ns)
        if latency_ns > budget_ns:
            over_budget += 1
            notes.append(
                f"{leg}_over_budget: observed {latency_ns} ns, beyond the protective "
                f"budget {budget_ns} ns"
            )
            continue  # one sample, one bucket: a late return is already a failure
        if raised is not None:
            non_ok += 1
            notes.append(f"{leg}_raised: the dispatch raised {raised}")
        elif result is not None and result.status is not OperationStatus.OK:
            non_ok += 1
            notes.append(f"{leg}_non_ok: the dispatch returned status {result.status.value!r}")
    return LegMeasurement(
        leg=leg,
        samples=samples,
        budget_ns=budget_ns,
        max_observed_ns=max_observed,
        over_budget_samples=over_budget,
        unreturned_samples=unreturned,
        non_ok_samples=non_ok,
        notes=tuple(notes),
    )


def measure_responsiveness(
    plugin: DispatchSurface,
    *,
    budget: ProtectiveBudget,
    load: LoadProfile,
    dispatch_probe: OperationRequest = DEFAULT_DISPATCH_PROBE,
    verify_probe: OperationRequest = DEFAULT_VERIFY_PROBE,
    observation_slack_ns: int = 100_000_000,
    monotonic: Callable[[], int] = time.monotonic_ns,
) -> ResponsivenessMeasurement:
    """Measure dispatch and verify latency under the documented load.

    ``plugin`` must already be open, and must read the SAME monotonic
    timebase as ``monotonic``: each dispatch carries ``monotonic() +
    budget`` as its deadline. ``observation_slack_ns`` is how long past the
    budget a dispatch is observed before it is recorded as unreturned.
    """
    if type(observation_slack_ns) is not int or observation_slack_ns < 0:
        raise ValueError("observation_slack_ns must be an integer >= 0")
    probes: dict[str, tuple[OperationRequest, int]] = {
        "dispatch": (dispatch_probe, budget.dispatch_ns),
        "verify": (verify_probe, budget.verify_ns),
    }
    legs: dict[str, LegMeasurement] = {}
    with _CpuLoad(load.workers):
        for leg in LEGS:
            request, budget_ns = probes[leg]
            legs[leg] = _measure_leg(
                plugin,
                leg=leg,
                request=request,
                budget_ns=budget_ns,
                load=load,
                observation_slack_ns=observation_slack_ns,
                monotonic=monotonic,
            )
    return ResponsivenessMeasurement(
        dispatch=legs["dispatch"], verify=legs["verify"], budget=budget, load=load
    )


def qualify_protective_responsiveness(
    plugin: DispatchSurface,
    *,
    plugin_id: str,
    budget: ProtectiveBudget,
    load: LoadProfile,
    dispatch_probe: OperationRequest = DEFAULT_DISPATCH_PROBE,
    verify_probe: OperationRequest = DEFAULT_VERIFY_PROBE,
    observation_slack_ns: int = 100_000_000,
    monotonic: Callable[[], int] = time.monotonic_ns,
    drain_timeout_s: float = DEFAULT_DRAIN_TIMEOUT_S,
) -> QualificationRecord:
    """Qualify a plugin's protective-path responsiveness and record the result.

    The outcome is ``pass`` only when every sample of both legs returned
    inside its budget with an ``ok`` status; otherwise ``failure``, and
    ``reasons`` names each failing leg with its measured figure. The record
    carries the load profile, the budget and the sample count beside the
    figure, and is validated by :func:`validate_qualification_record` on
    the way out — a record this function returns can never be a lying pass.

    ``drain_timeout_s`` bounds the wait for dispatches that did not return
    before the harness hands the plugin back.
    """
    if not plugin_id:
        raise ValueError("plugin_id is required on a qualification record")
    measurement = measure_responsiveness(
        plugin,
        budget=budget,
        load=load,
        dispatch_probe=dispatch_probe,
        verify_probe=verify_probe,
        observation_slack_ns=observation_slack_ns,
        monotonic=monotonic,
    )
    _drain(drain_timeout_s)
    reasons: list[str] = []
    for leg in LEGS:
        measured = getattr(measurement, leg)
        if measured.failing_samples:
            reasons.extend(measured.notes)
            reasons.append(
                f"{leg}_failed: {measured.failing_samples} of {measured.samples} dispatches "
                "were not inside the protective budget with status 'ok'"
            )
    record = QualificationRecord(
        plugin_id=plugin_id,
        outcome="failure" if reasons else "pass",
        reasons=tuple(reasons),
        responsiveness=measurement,
    )
    validate_qualification_record(record.to_json())
    return record


def _drain(timeout_s: float) -> None:
    """Wait for this harness's dispatch workers that are still running."""
    deadline = time.monotonic() + timeout_s
    for thread in threading.enumerate():
        if thread.name != "qualification-dispatch" or thread is threading.current_thread():
            continue
        thread.join(max(0.0, deadline - time.monotonic()))


def _require_int(value: Any, name: str, *, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise QualificationRecordRejected("responsiveness_invalid")
    return value


def validate_qualification_record(record: Mapping[str, Any]) -> None:
    """Refuse a qualification record whose outcome its measurements do not support.

    A ``pass`` requires the ``protective_responsiveness`` block, well
    formed, with every sample of both legs inside its budget, returned, and
    ``ok``. A ``failure`` record is honest with or without measurements.
    Raises :class:`QualificationRecordRejected` with the reason
    ``not_qualification_record``, ``outcome_invalid``,
    ``responsiveness_absent``, ``responsiveness_invalid`` or
    ``responsiveness_lying_pass``.
    """
    if record.get("record_type") != RECORD_TYPE:
        raise QualificationRecordRejected("not_qualification_record")
    outcome = record.get("outcome")
    if outcome not in OUTCOMES:
        raise QualificationRecordRejected("outcome_invalid")
    block = record.get(RESPONSIVENESS_FIELD)
    if block is None:
        if outcome == "pass":
            raise QualificationRecordRejected("responsiveness_absent")
        return
    if not isinstance(block, Mapping):
        raise QualificationRecordRejected("responsiveness_invalid")

    budget = block.get("budget")
    load = block.get("load")
    legs = block.get("legs")
    if (
        not isinstance(budget, Mapping)
        or not isinstance(load, Mapping)
        or not isinstance(legs, Mapping)
    ):
        raise QualificationRecordRejected("responsiveness_invalid")
    budgets = {
        name: _require_int(budget.get(f"{name}_ns"), f"{name}_ns", minimum=1) for name in LEGS
    }
    _require_int(load.get("workers"), "workers", minimum=0)
    planned_samples = _require_int(load.get("samples"), "samples", minimum=1)
    if not isinstance(load.get("kind"), str) or not load["kind"]:
        raise QualificationRecordRejected("responsiveness_invalid")

    for leg in LEGS:
        measured = legs.get(leg)
        if not isinstance(measured, Mapping):
            raise QualificationRecordRejected("responsiveness_invalid")
        samples = _require_int(measured.get("samples"), "samples", minimum=1)
        if _require_int(measured.get("budget_ns"), "budget_ns", minimum=1) != budgets[leg]:
            raise QualificationRecordRejected("responsiveness_invalid")
        observed = measured.get("max_observed_ns")
        if observed is not None:
            _require_int(observed, "max_observed_ns", minimum=0)
        over_budget = _require_int(
            measured.get("over_budget_samples"), "over_budget_samples", minimum=0
        )
        unreturned = _require_int(
            measured.get("unreturned_samples"), "unreturned_samples", minimum=0
        )
        non_ok = _require_int(measured.get("non_ok_samples"), "non_ok_samples", minimum=0)
        # The buckets are disjoint and bounded by the samples taken (a leg
        # ends at its first unreturned dispatch, so it may take fewer than
        # the profile planned); a figure exists exactly when a dispatch
        # returned. A record that contradicts this describes no real run.
        consistent = (
            samples <= planned_samples
            and unreturned <= over_budget
            and over_budget + non_ok <= samples
            and (observed is None) == (unreturned == samples)
        )
        if not consistent:
            raise QualificationRecordRejected("responsiveness_invalid")
        if outcome != "pass":
            continue
        lying = (
            over_budget > 0
            or unreturned > 0
            or non_ok > 0
            or observed is None
            or observed > budgets[leg]
        )
        if lying:
            raise QualificationRecordRejected("responsiveness_lying_pass")
