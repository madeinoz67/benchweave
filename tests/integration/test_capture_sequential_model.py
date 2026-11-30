"""The slice-1 sequential-model quantities (Decision 1's measurement).

Disclosure, not a decision input (C10): these numbers CHARACTERISE the
globally serialized model slices 1–2 ship — they are not evidence that the
serial model is acceptable. Row 1's live reopen arm is the slice-2 poll
engine; no green number here may be cited as evidence the serial model is
acceptable.

Quantities (record item 10, amended by B2/C4/C5/C14):

1. Monitor gap during a deadline-max capture — ticks freeze while the
   blocking capture dispatch is in flight (the wrapper has no tick inside
   a dispatch). Fixture per C4: the adapter's natural duration (~800 ms of
   paced chunks) exceeds the declared budget (50 ms) + tolerance, so the
   bound arm is discriminable — the revert-map row is G5's ``bounded()``
   timeout arm (disable it and the gap tracks the adapter's natural
   duration, failing the bound).
2. Queued-run delay — driven through the REAL ``RunWorker`` (B2): a fake
   ``build_run`` whose ``start_run`` performs the capture dispatch, two
   submits, the second's start delay ≈ the remaining capture duration.
3. Second-dispatch lock-block — a helper-thread ``write`` dispatch during
   the capture blocks on the bridge ``RLock`` (reentrant per thread; the
   helper cannot deadlock); measured wait ≈ remaining capture duration.
   Its ceiling is the D4' in-run-relative form (realized dispatch +
   TOLERANCE_MS; slice 4 finished the family) and the cut asserts
   ``UNKNOWN`` directly.
4. Store contention (C5): the holder acquires the write lock MID-capture
   (between appends — hold-from-start only stresses the gate region); the
   asserted signal is the classification outcome (writer-originated
   ``OperationalError`` → RESOURCE_LIMIT, session NOT poisoned, staging
   reclaimed). The stretch magnitude under a release-before-timeout hold
   is reported as row-9 input (the busy-timeout clamp itself is row-9
   scope).

Assertions are orderings with generous per-quantity tolerances (the
TOLERANCE_MS model bands and the queued-run delay's BUDGET_MS−40..+300
band, over ~50–300 ms fixtures) — CI-stable on the lanes that exist (no
Windows lane). Monitor prerequisites per C14: active lease, phase=body, bench
signals, a non-tripping policy — the fixture fails loudly if the wrapper
is dropped to "simplify" (the priming dispatch asserts ticks and reads
actually flow).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from benchweave.content.capture_services import build_capture_services
from benchweave.content.capture_store import CaptureStagingStore
from benchweave.content.store import ContentStore
from benchweave.control.clocking import SystemClock
from benchweave.control.coordinator import _MonitoringPlugin, _RunMonitor
from benchweave.control.protection import bench_poll_ns
from benchweave.host.otdp_bridge import OTDPBridge
from benchweave.host.plugin import SimulationInfo
from benchweave.host.services import QuotaLimits
from benchweave.host.types import (
    DispatchState,
    ErrorCode,
    OperationRequest,
    OperationResult,
    OperationStatus,
    OperationVerb,
)
from benchweave.interfaces.worker import RunWorker
from benchweave.state.store import Store

# The file IS one of the two real-paced rigs (issue #241 slice 1): every
# quantity here asserts a wall-clock band (per-quantity tolerances — e.g.
# TOLERANCE_MS on the model bands, BUDGET_MS−40..+300 on the queued-run
# delay — over ~50–300 ms fixtures), so the whole module runs serialized
# in the dedicated timing lane.
pytestmark = [pytest.mark.timing]

BUDGET_MS = 50
TOLERANCE_MS = 150

BENCH_ID = "bench.seq-model"
BENCH_SIGNALS = [
    {
        "id": "sig-temp",
        "source": {"device_id": "dev-1", "kind": "parameter", "parameter": "temp"},
        "max_age_ms": 600_000,
    }
]


def _now_iso() -> str:
    return SystemClock().now_iso()


class CapturingAdapter:
    """Serves bench-signal reads (and a scalar write receipt) plus a
    chunk-paced capture whose natural duration (~2 ms per chunk) exceeds
    the declared budget."""

    def __init__(self, *, chunks: int = 100, chunk_bytes: int = 8) -> None:
        self.chunks = chunks
        self.chunk_bytes = chunk_bytes
        self.calls = 0
        self.services: Any = None

    async def open(self, descriptor: dict[str, Any], services: Any, context: Any) -> None:
        self.services = services

    async def close(self, context: Any) -> None:
        pass

    async def execute(self, request: dict[str, Any], context: Any) -> dict[str, Any]:
        self.calls += 1
        verb = request["verb"]
        if verb == "read":
            return {
                "operation_id": request["operation_id"],
                "verb": "read",
                "status": "ok",
                "data": {
                    "parameter": request["arguments"]["parameter"],
                    "value": 23.5,
                    "unit": "Cel",
                    "observed_at": _now_iso(),
                    "age_ms": 0,
                    "quality": "valid",
                    "source": "device",
                },
            }
        if verb == "write":
            return {
                "operation_id": request["operation_id"],
                "verb": "write",
                "status": "ok",
                "data": {
                    "parameter": request["arguments"]["parameter"],
                    "requested_value": request["arguments"]["value"],
                    "effective_value": request["arguments"]["value"],
                    "assurance": "dispatched",
                },
            }
        if verb != "capture":
            raise ValueError(f"unsupported verb {verb!r}")
        capture_id = request["arguments"]["capture_id"]
        for _ in range(self.chunks):
            if context.is_cancelled():
                break
            await self.services.artifact_append(capture_id, b"\x01" * self.chunk_bytes, context)
            await asyncio.sleep(0.002)  # honest paced traffic, ~2 ms/chunk
        manifest = await self.services.artifact_finalise(
            capture_id,
            {
                "format": "waveform_f64le",
                "started_at": _now_iso(),
                "sample_interval_s": 0.001,
                "unit": "V",
            },
            context,
        )
        return {
            "operation_id": request["operation_id"],
            "verb": "capture",
            "status": "ok",
            "data": manifest,
        }


class MonitoredHarness:
    """A bridge + controller + monitor (real _RunMonitor, phase=body, an
    active lease, one bench signal, a non-tripping policy), with every
    tick's start time recorded on the real monotonic clock."""

    def __init__(
        self,
        db_path: Path,
        *,
        chunks: int = 400,
        busy_timeout_ms: int | None = None,
        services_clock: Callable[[], float] | None = None,
    ) -> None:
        self.clock = SystemClock()
        self.wall = SystemClock()
        open_kwargs: dict[str, Any] = {"check_same_thread": False}
        if busy_timeout_ms is not None:
            # Row B commissioning: the capture dispatch clamp derives from
            # the open default, so the contention tests commission here
            # (the old runtime-pragma override is overridden by the clamp
            # window during a dispatch).
            open_kwargs["busy_timeout_ms"] = busy_timeout_ms
        self.store = Store.open(db_path, **open_kwargs)
        content = ContentStore(self.store)
        raw = {
            "id": "dev.local.seq-model",
            "descriptor_version": "1.0.0",
            "integration": {"adapter": {"permissions": ["artifact_writer"]}},
        }
        blob = json.dumps(raw, sort_keys=True).encode()
        digest = hashlib.sha256(blob).hexdigest()
        content.put_document(blob, digest, raw, "otdp-descriptor", _now_iso())
        self.writer = CaptureStagingStore(
            self.store, max_capture_bytes=8192, max_dataset_bytes=8192
        )
        bundle, controller = build_capture_services(
            descriptor_digest=digest,
            content=content,
            writer=self.writer,
            # Row 12 attempt 2 (issue #241): the bundle clock is the
            # existing injection seam, F6-pinned (the whole deadline path
            # — entry checks, bounded(), the dispatch clamp, cooperative
            # cancellation — reads this clock and no hidden second one;
            # the store reads no clock at all, STO-1). A test that hands a
            # dilated clock here moves every deadline the bridge consumes
            # onto a slower timebase while everything the test MEASURES
            # stays on the real clock. None keeps today's exact behavior.
            clock=services_clock if services_clock is not None else time.monotonic,
            wall=self.wall.now_iso,
            quota=QuotaLimits(max_dataset_bytes=8192, max_evidence_entries=50, max_event_batch=10),
            context_key="seq-model-session",
        )
        assert controller is not None
        self.controller = controller
        self.adapter = CapturingAdapter(chunks=chunks)
        self.bridge = OTDPBridge(
            self.adapter,
            descriptor={
                "capture_formats": ["waveform_f64le", "raw_binary"],
                "capture_limits": {"max_samples": 1024, "max_bytes": 8192},
            },
            services=bundle,
            simulation=SimulationInfo(True, "Synthetic"),
            capture=self.controller,
        )
        self.bridge.plugin_open(object())
        self.lease = self.store.next_lease(
            BENCH_ID, "lease-seq", holder="run-seq", expires_at="2030-01-01T00:00:00Z"
        )
        self.monitor = _RunMonitor(
            self.store,
            BENCH_ID,
            {"continuous_conditions": []},  # non-tripping policy (C14)
            {"signals": BENCH_SIGNALS},
            {},
            self.clock,
            self.wall,
            run_id="run-seq",
            lease_sequence=self.lease.sequence,
        )
        self.monitor.phase = "body"
        self.plugin = _MonitoringPlugin(self.bridge, self.monitor)
        self.tick_times: list[int] = []
        self._original_tick = self.monitor.tick
        self.monitor.tick = self._recording_tick  # type: ignore[method-assign]
        # C14: the fixture fails loudly if the wrapper is dropped — the
        # priming dispatch proves ticks flow and signal reads serve.
        primed = self.plugin.dispatch(
            OperationRequest.read("prime", parameter="temp"),
            deadline_ns=self.deadline_ns(2000),
        )
        assert primed.status is OperationStatus.OK, "monitoring fixture degenerate"
        assert len(self.tick_times) >= 2, "the wrapper never ticked"

    def _recording_tick(self) -> None:
        self.tick_times.append(self.clock.now_ns())
        self._original_tick()

    def deadline_ns(self, milliseconds: float) -> int:
        """A deadline on the REAL monotonic base: the bridge compares
        services.monotonic() seconds against deadline_ns/1e9, so with the
        default services clock the two timebases coincide — and a harness
        whose services clock runs DILATION_S behind the real base puts the
        deadline DILATION_S AHEAD on the services clock (the literal's
        real-time cut becomes nominal + DILATION_S; the literal itself
        never changes)."""
        return int((time.monotonic() + milliseconds / 1000) * 1_000_000_000)

    def capture_request(self, capture_id: str = "cap-seq") -> OperationRequest:
        # chunks == sample_count: the adapter appends exactly count×8 bytes
        # (the finalise byte check), paced at ~2 ms per chunk — a natural
        # duration (~200 ms) far above the measurement budget (50 ms).
        return OperationRequest(
            "op-capture",
            OperationVerb.CAPTURE,
            {
                "capture_id": capture_id,
                "format": "waveform_f64le",
                "sample_count": 100,
                "max_bytes": 1024,
            },
        )

    def max_tick_gap_ms(self) -> float:
        times = self.tick_times
        assert len(times) >= 3, "not enough ticks to measure a gap"
        gap_ns = max(b - a for a, b in zip(times, times[1:], strict=False))
        return gap_ns / 1_000_000

    def close(self) -> None:
        self.store.close()


def test_monitor_gap_during_a_deadline_max_capture(tmp_path: Path) -> None:
    """Quantity 1. Bound: the gap stays within the REALIZED dispatch
    duration + the epilogue tolerance, both measured in-run (D4', folded
    by trigger 2026-10-01: the absolute ``BUDGET_MS + TOLERANCE_MS`` form
    redded on PR #324's timing lane at gap 354.6 vs 200 — the cut's
    cancellation path stretches under host load and the gap tracks the
    dispatch, so the ceiling references what the run realized). The
    bridge's ``bounded()`` deadline still enforces the cut: the revert
    arm (the timeout disabled — the adapter then runs past the budget to
    its natural or quota-terminated completion, observed ~330–800 ms) is
    caught by the UNKNOWN-status assert below — which is why the status
    assert and the ``>= BUDGET_MS - 40`` floor are unchanged. Blackout
    reality: the gap reaches the dispatch duration — ticks genuinely
    freeze (if this ever fails the serial model changed and the
    disclosure is stale). Poll-cadence ratio is REPORTED, never
    thresholded (row 1's input, decided by the owner)."""
    harness = MonitoredHarness(tmp_path / "gap.db")
    try:
        poll_ms = bench_poll_ns({"signals": BENCH_SIGNALS}) / 1_000_000
        dispatch_start = time.monotonic()
        result = harness.plugin.dispatch(
            harness.capture_request(), deadline_ns=harness.deadline_ns(BUDGET_MS)
        )
        dispatch_duration_ms = (time.monotonic() - dispatch_start) * 1000
        gap_ms = harness.max_tick_gap_ms()
        print(
            f"\nmonitor gap: {gap_ms:.1f} ms (dispatch realized "
            f"{dispatch_duration_ms:.1f} ms) over poll cadence {poll_ms:.1f} ms"
            f" (ratio {gap_ms / poll_ms:.1f}x), outcome {result.status.value}"
        )
        assert result.status is OperationStatus.UNKNOWN  # the budget cut it
        # D4': the ceiling references the realized dispatch duration — the
        # cut's cancellation path is host-load-shaped and the gap tracks it.
        assert gap_ms <= dispatch_duration_ms + TOLERANCE_MS
        assert gap_ms >= BUDGET_MS - 40  # the blackout: ticks froze ~the budget
    finally:
        harness.close()


def _queued_delay_breaches(delay_ms: float, run1_start_to_end_ms: float) -> bool:
    """D4' band form, shared by the queued-run test and its synthetic
    worst-case pin: run 2's queue delay stays within run 1's MEASURED
    start-to-end plus the 300 ms worker handoff slop — the band's
    original comment said the tolerance exists for run-1's init, which
    the measurement now captures directly instead of guessing (the
    absolute ``BUDGET_MS + 300`` form redded twice in-lane: 484.9 and
    371.8 vs 350, census Evidence A)."""
    return delay_ms > run1_start_to_end_ms + 300


def test_queued_run_delay_behind_a_capture(tmp_path: Path) -> None:
    """Quantity 2 through the REAL RunWorker (B2): run 1's start_run
    performs the deadline-max capture; run 2 (submitted immediately
    after) starts only once run 1 drains — the one-worker FIFO shape.
    D4' (folded by trigger 2026-10-01): the ceiling references run 1's
    measured start-to-end plus the handoff slop; the wait floor is
    unchanged — run 2 still has to wait out the capture."""
    events: dict[str, float] = {}

    class FakeRun:
        def __init__(self, capture: bool) -> None:
            self._capture = capture

        def start_run(self, run_id: str, principal_id: str) -> None:
            events[f"{run_id}:start"] = time.monotonic()
            if not self._capture:
                return
            harness = MonitoredHarness(tmp_path / "worker-run.db")
            try:
                result = harness.plugin.dispatch(
                    harness.capture_request(), deadline_ns=harness.deadline_ns(BUDGET_MS)
                )
                assert result.status is OperationStatus.UNKNOWN
            finally:
                harness.close()
                events[f"{run_id}:end"] = time.monotonic()

        def cancel(self, run_id: str, principal_id: str) -> None:
            return None

    def build_run(run_id: str, principal_id: str, binding: Any, store: Any) -> Any:
        return FakeRun(capture=run_id == "run-capture")

    store = Store.open(tmp_path / "worker-queue.db")
    content = ContentStore(store)
    # The completion emit anchors its bench event on the bench's
    # configuration row (operations._resolve_event_evidence refuses an
    # event with no document anchor) — seed one.
    store.put_bench(BENCH_ID, 1, "qualification", "{}", "licence", _now_iso())
    try:
        worker = RunWorker(store, content, build_run=build_run, now_iso=_now_iso)
        worker.start()
        worker.submit("run-capture", "p1", {"id": "b1"}, BENCH_ID)
        events["run-queued:submit"] = time.monotonic()
        worker.submit("run-queued", "p2", {"id": "b2"}, BENCH_ID)
        worker.join(timeout=30)
        delay_ms = (events["run-queued:start"] - events["run-queued:submit"]) * 1000
        run1_ms = (events["run-capture:end"] - events["run-capture:start"]) * 1000
        print(
            f"\nqueued-run delay: {delay_ms:.1f} ms behind a {BUDGET_MS} ms "
            f"capture (run 1 measured {run1_ms:.1f} ms start-to-end)"
        )
        assert delay_ms >= BUDGET_MS - 40  # the second run waited out the capture
        assert not _queued_delay_breaches(delay_ms, run1_ms)
    finally:
        store.close()


def test_queued_delay_band_refuses_a_delay_past_run1_plus_slop() -> None:
    """D4' RED arm for the queued family (it has no planted adversarial
    arm): the relativized bound still REFUSES a delay that exceeds run
    1's measured start-to-end + 300 — a worker that parks run 2 for
    800 ms behind a 450 ms run 1 breaches (800 > 750); the honest shape
    (340 behind a 300 ms run 1) clears. Pins the shared band form the
    real test asserts, so a future widening of the slop or a direction
    flip reds here first."""
    assert _queued_delay_breaches(800.0, 450.0), "a delay past run-1 + 300 must breach the D4' band"
    assert not _queued_delay_breaches(340.0, 300.0)


def _lock_block_breaches(wait_ms: float, realized_dispatch_ms: float) -> bool:
    """D4' band form, shared by the lock-block test and its synthetic
    worst-case pin: the helper's lock wait stays within the capture's
    realized dispatch duration plus TOLERANCE_MS. The absolute
    ``BUDGET_MS + TOLERANCE_MS`` form redded twice in-lane since slice 3
    kept it (302.4 and 258.7 vs 200, census row 3): the helper waits out
    the capture's cancellation path, which is host-load-shaped, so the
    ceiling references what the run realized."""
    return wait_ms > realized_dispatch_ms + TOLERANCE_MS


def test_lock_block_band_refuses_a_wait_past_realized_plus_tolerance() -> None:
    """D4' RED arm for the lock-block family (no planted adversarial arm,
    the ``_queued_delay_breaches`` precedent): the relativized bound still
    REFUSES a helper wait past the realized dispatch + TOLERANCE_MS — a
    302.4 ms wait beside a 150 ms realized dispatch breaches (302.4 >
    300); the honest shapes clear (the observed stretched presentation,
    258.7 beside a 258 realized dispatch, and the quiet 56.2 beside 60).
    Pins the shared band form, so a future widening of the tolerance or a
    direction flip reds here first."""
    assert _lock_block_breaches(302.4, 150.0), (
        "a wait past realized + TOLERANCE_MS must breach the D4' band"
    )
    assert not _lock_block_breaches(258.7, 258.0)
    assert not _lock_block_breaches(56.2, 60.0)


#: The lock-block floor: a real slice of the capture must still be locked
#: when the helper's dispatch begins. Unchanged at 20 ms (issue #241).
MIN_BLOCK_MS = 20
#: The fresh-attempt budget — the continuity belt's fixed three attempts
#: (ADR 0001-retry-stable-timing-belt-fixtures.md).
LOCK_BLOCK_ATTEMPTS = 3


class _LockBlockStarved(AssertionError):
    """The host starved the fixture before the measured window opened, so
    no lock block happened and nothing was measured.

    ``AssertionError`` subclass on the continuity belt's precedent
    (``TrialInfrastructureError``): an exhausted budget still fails the
    test as an assertion, and the retry matcher inspects the TYPE, never
    message text. ADR 0001-retry-stable-timing-belt-fixtures.md's rule
    applied here — a trial whose measured dispatch never ran because the
    host starved the fixture before it is an infrastructure failure, not a
    measurement, and is retried on a fresh run under a fixed budget. Both
    presentations count: the helper's dispatch began too late to meet the
    lock, or the capture was cut before its first append.
    """


def _lock_block_attempt(tmp_path: Path, attempt: int) -> None:
    """One lock-block measurement on a fresh harness (the attempt index
    keeps the stores isolated, as the continuity belt does).

    The belt seam: the helper thread is PARKED at the door before the
    capture opens (it waits on ``helper_gate``, set by the capture's first
    append), so the measured window holds the lock wait, not the fixture's
    own thread creation. When the host still starves the fixture past the
    capture, the trial raises ``_LockBlockStarved`` so the fresh-attempt
    belt re-measures instead of redding a floor that was never exercised.
    """
    harness = MonitoredHarness(tmp_path / f"lock-block-{attempt}.db")
    helper: threading.Thread | None = None
    helper_joined = False
    first_append = threading.Event()
    helper_gate = threading.Event()
    try:
        original_append = harness.writer.append

        def observed_append(capture_id: str, data: bytes, context_key: str) -> None:
            original_append(capture_id, data, context_key)
            first_append.set()
            helper_gate.set()

        harness.writer.append = observed_append  # type: ignore[method-assign]
        outcome: dict[str, Any] = {}

        def blocked_write() -> None:
            helper_gate.wait(timeout=30)
            outcome["start"] = time.monotonic()
            outcome["result"] = harness.bridge.dispatch(
                OperationRequest.write("op-w", parameter="temp", value=1),
                deadline_ns=harness.deadline_ns(BUDGET_MS + TOLERANCE_MS),
            )
            outcome["end"] = time.monotonic()

        helper = threading.Thread(target=blocked_write)
        helper.start()
        request = harness.capture_request()
        capture_result: dict[str, Any] = {}

        def run_capture() -> None:
            capture_result["start"] = time.monotonic()
            capture_result["result"] = harness.plugin.dispatch(
                request, deadline_ns=harness.deadline_ns(BUDGET_MS)
            )
            capture_result["end"] = time.monotonic()

        capture_thread = threading.Thread(target=run_capture)
        capture_thread.start()
        if not first_append.wait(timeout=10):
            # The capture's own 50 ms deadline can expire while the host
            # has the process frozen, so the dispatch is cut before its
            # first chunk: the fixture was starved BEFORE the measured
            # window opened. Same class as a starved helper start — no
            # lock block was measured (the continuity belt's rule).
            capture_thread.join(timeout=30)
            raise _LockBlockStarved(
                f"attempt {attempt}: the capture appended no chunk within 10 s —"
                " the host starved the capture before its first append, so no"
                " lock block was measured"
            )
        capture_thread.join(timeout=30)
        helper.join(timeout=30)
        helper_joined = True
        wait_ms = (outcome["end"] - outcome["start"]) * 1000
        realized_dispatch_ms = (capture_result["end"] - capture_result["start"]) * 1000
        # How much of the capture the helper's dispatch still met inside
        # the lock — the quantity the floor's meaning rests on.
        overlap_ms = (capture_result["end"] - outcome["start"]) * 1000
        print(
            f"\nsecond-dispatch lock-block (attempt {attempt}): helper waited"
            f" {wait_ms:.1f} ms (capture realized {realized_dispatch_ms:.1f} ms)"
        )
        if overlap_ms < MIN_BLOCK_MS:
            if overlap_ms < 0:
                timing = f"{abs(overlap_ms):.1f} ms after the capture released"
            else:
                timing = f"{overlap_ms:.1f} ms before the capture released"
            raise _LockBlockStarved(
                f"attempt {attempt}: the helper's dispatch began {timing}"
                f" (waited {wait_ms:.1f} ms, capture realized"
                f" {realized_dispatch_ms:.1f} ms) — the host starved the"
                " fixture, so no lock block was measured"
            )
        # The cut-proof, deterministic and load-immune: the bridge's
        # bounded() deadline cut the capture at budget — UNKNOWN, never an
        # OK that merely completed late. (AR-3a, B-B2: with the cut
        # disabled the capture lands ERROR at its natural completion — the
        # quota reservation exceeds at the final append, the AR-3a build
        # measurement — and THIS assert reds first: the relativized
        # ceiling alone admits a late cut; the floor family's monitor-gap
        # floor is the systemic counterweight, disclosed.)
        assert capture_result["result"].status is OperationStatus.UNKNOWN
        # The capture's budget expiry poisons the session, so the helper's
        # dispatch REFUSES once the lock releases ("A fresh opened bridge is
        # required") — the measured quantity is the WAIT, and that a result
        # came back at all proves the block released.
        assert outcome["result"].status is OperationStatus.ERROR
        helper_error = outcome["result"].error
        assert helper_error is not None and "fresh opened bridge" in helper_error.message
        assert wait_ms >= MIN_BLOCK_MS  # it waited out a real slice of the capture
        # D4': the ceiling references the realized dispatch — the same
        # in-run-relative form monitor-gap and queued-run already use.
        assert not _lock_block_breaches(wait_ms, realized_dispatch_ms)
    finally:
        helper_gate.set()
        if helper is not None and not helper_joined:
            helper.join(timeout=30)
        harness.close()


def test_second_dispatch_lock_block(tmp_path: Path) -> None:
    """Quantity 3 (B2's relabel: bridge-level second-dispatch lock-block).
    A helper-thread write dispatch issued mid-capture blocks on the bridge
    RLock — the RLock is reentrant per thread, so the helper cannot
    deadlock; its measured wait ≈ the remaining capture duration.

    D4' completion (issue #241 slice 4, folded by trigger — the absolute
    ``BUDGET_MS + TOLERANCE_MS`` ceiling redded twice in-lane since slice
    3 kept it: 302.4 then 258.7 vs 200, census row 3): the ceiling
    references the capture thread's realized dispatch duration, stamped
    in-run around the real dispatch, and the cut gains its own
    deterministic assert — ``status is UNKNOWN`` on the capture result.
    The helper blocks on a lock the capture holds, so its wait cannot
    exceed the realized dispatch plus its own refusal path; under load
    both stretch together and the ratio holds. The floor (>= 20) and the
    ordering asserts are unchanged. Disclosed interaction, unchanged: the
    helper's own dispatch deadline stays ``BUDGET_MS + TOLERANCE_MS``;
    both observed red presentations (258.7 and 302.4 ms waits) still
    returned the "fresh opened bridge" refusal, because the door's
    latched-failure check is evaluated before the deadline branch.

    Load robustness (issue #241 slice 5, census row 3 — the observed
    ``wait_ms`` 4.22 / 2.24 / 3.30 / 1.68 ms floor reds under host load):
    the measurement is stabilized at the fixture seam, never by moving the
    floor. Two changes, both disclosure-only for the band: the helper is
    parked before the capture opens (its thread creation is out of the
    measured window), and each fresh attempt must SEE the block — a helper
    whose dispatch began inside the last ``MIN_BLOCK_MS`` of the capture
    measured no block at all, and a capture starved before its first
    append never opened the window. Both presentations are retried on a
    fresh harness under the belt's fixed budget (ADR
    0001-retry-stable-timing-belt-fixtures.md). The floor, the ceiling and
    the ordering asserts are untouched; an exhausted budget fails as an
    assertion naming every attempt's evidence."""
    starved: list[str] = []
    for attempt in range(LOCK_BLOCK_ATTEMPTS):
        try:
            _lock_block_attempt(tmp_path, attempt)
            return
        except _LockBlockStarved as starved_attempt:
            starved.append(str(starved_attempt))
    raise AssertionError(
        "no lock block was measured — the host starved the helper's dispatch"
        f" past the capture on all {LOCK_BLOCK_ATTEMPTS} attempts: " + " | ".join(starved)
    )


def test_store_contention_mid_capture_stretches_then_classifies(tmp_path: Path) -> None:
    """C5: the holder acquires the write lock MID-capture (between
    appends). Release-before-timeout: the dispatch stretches by the hold
    and still succeeds (the stretch is REPORTED — row-9 input; the
    busy-timeout clamp itself is row-9 scope and landed with issue #176
    row B). Hold past the store's busy timeout: the writer-originated
    OperationalError classifies RESOURCE_LIMIT, the session survives and
    staging is reclaimed — the asserted signals, not the magnitudes.
    Row B: the busy timeout is commissioned at open (300 ms) and the
    dispatch clamp derives from it — arm 1's 2000 ms deadline literal is
    byte-identical but its REAL cut sits at ~22 s via the dilated
    services timebase, so the clamp sees ~22 s of remaining, resolves to
    the commissioned 300 ms open default (more margin than a 2 s literal
    ever left) and this shape is unchanged."""
    # Row 12 attempt 2 (issue #241): arm 1's dispatch deadline is pure
    # scaffolding — its only job is to NEVER bind on the success path. A
    # magnitude derivation cannot deliver that property (attempt 1's
    # in-run budget was killed: an uncontended reference shares no
    # load-shaped term with a contended arm and no term at all with
    # episodic stalls), so the property is delivered as a TIMEBASE
    # separation instead: every literal stays byte-identical on the real
    # monotonic base while the services clock — the one clock the
    # bridge's deadline path reads — runs DILATION_S behind it. Arm 1's
    # 2000 ms literal then cuts at real ~22 s (52x the 416.3 ms quiet
    # total, ~10x this file's worst documented quiet-to-CI stretch),
    # while everything this test MEASURES — the pacing sleeps, the
    # holder's lock and sleeps, SQLite's busy handler, the stretch below
    # — stays on the real clock.
    DILATION_S = 20.0
    arm1_deadline_ms = 2000
    harness = MonitoredHarness(
        tmp_path / "contention.db",
        chunks=100,
        busy_timeout_ms=300,
        services_clock=lambda: time.monotonic() - DILATION_S,
    )
    try:
        db_path = str(harness.store.connection.execute("PRAGMA database_list").fetchone()[2])

        def hold_lock(seconds: float) -> None:
            contender = sqlite3.connect(db_path, timeout=5.0)
            try:
                contender.execute("BEGIN IMMEDIATE")
                time.sleep(seconds)
                contender.rollback()
            finally:
                contender.close()

        # The reference capture (the same paced workload, uncontended) is a
        # PROBE, not a budget input: attempt 1's in-run derivation was
        # killed precisely because an uncontended reference cannot bound a
        # contended arm. Its printed wall is the regime datum that
        # classifies any future red (a uniform stall scales it with arm 1;
        # a differential stall leaves it quiet while arm 1 reddens). It
        # runs BEFORE the first_append wrap below — its own first append
        # must not set the event arm 1 sequences on.
        ref_started = time.monotonic()
        reference = harness.plugin.dispatch(
            harness.capture_request("cap-ref"),
            deadline_ns=harness.deadline_ns(10_000),
        )
        reference_ms = (time.monotonic() - ref_started) * 1000
        # Stamps print BEFORE the assert they diagnose: the timing lane
        # replays captured stdout only for FAILING tests, so a print placed
        # after an assert is unreachable on exactly the red it exists for
        # (attempt 1's only diagnostic sat after the failing assert — every
        # red was blind).
        print(f"\nreference capture wall: {reference_ms:.1f} ms (uncontended probe)")
        assert reference.status is OperationStatus.OK, "reference capture degenerate"

        # Arm 1 — release (150 ms) before the busy timeout (300 ms): the
        # mid-capture append waits the hold out; the capture completes.
        # The deadline literal stays 2000 ms (the historical value); the
        # dilated services timebase — not a retuned constant — is what
        # keeps it from ever binding on the success path.
        first_append = threading.Event()
        original_append = harness.writer.append
        arm1_appends: dict[str, Any] = {"count": 0, "first": None}

        def observed_append(capture_id: str, data: bytes, context_key: str) -> None:
            original_append(capture_id, data, context_key)
            arm1_appends["count"] += 1
            if arm1_appends["first"] is None:
                arm1_appends["first"] = time.monotonic()
            first_append.set()

        harness.writer.append = observed_append  # type: ignore[method-assign]
        arm1_result: dict[str, OperationResult] = {}
        arm1_timing: dict[str, float] = {}

        def arm1_capture() -> None:
            arm1_timing["start"] = time.monotonic()
            arm1_result["result"] = harness.plugin.dispatch(
                harness.capture_request("cap-stretch"),
                deadline_ns=harness.deadline_ns(arm1_deadline_ms),
            )
            arm1_timing["end"] = time.monotonic()

        t1 = threading.Thread(target=arm1_capture)
        t1.start()
        assert first_append.wait(timeout=10), "arm 1 capture never appended"
        holder = threading.Thread(target=hold_lock, args=(0.15,))
        holder.start()
        holder.join(timeout=10)
        t1.join(timeout=30)
        # A dispatch that never returned by the 30 s join is a HANG, not a
        # deadline cut — the dilated cut returns at real ~22 s, inside the
        # join — so red loudly by name instead of KeyErroring on the OK
        # assert below.
        if "result" not in arm1_result:
            pytest.fail("arm 1 dispatch did not return within the 30 s join — hung, not cut")
        # Stamps BEFORE the asserts they diagnose (the lane replays captured
        # stdout only for failing tests — see the reference block).
        stretch_ms = (arm1_timing["end"] - arm1_timing["start"]) * 1000
        first_append_ms = (arm1_appends["first"] - arm1_timing["start"]) * 1000
        print(
            f"\ncontention stretch (release-before-timeout): {stretch_ms:.1f} ms"
            f" (reference {reference_ms:.1f} ms; arm-1 deadline literal"
            f" {arm1_deadline_ms:.0f} ms on services clock dilated"
            f" -{DILATION_S:.0f} s, real cut ~{arm1_deadline_ms / 1000 + DILATION_S:.0f} s)"
        )
        print(f"arm-1 first append at {first_append_ms:.1f} ms, appends {arm1_appends['count']}")
        assert arm1_result["result"].status is OperationStatus.OK
        assert stretch_ms >= 110  # the hold was waited out mid-capture

        # Arm 2 — hold (600 ms) past the busy timeout (300 ms): classified.
        # (No pre-open: the bridge's G3 gate opens the capture itself.)
        appended = threading.Event()
        arm2_appends: dict[str, Any] = {"first": None}

        def counted_append(capture_id: str, data: bytes, context_key: str) -> None:
            original_append(capture_id, data, context_key)
            if arm2_appends["first"] is None:
                arm2_appends["first"] = time.monotonic()
            appended.set()

        harness.writer.append = counted_append  # type: ignore[method-assign]
        arm2_result: dict[str, OperationResult] = {}
        arm2_timing: dict[str, float] = {}

        def arm2_capture() -> None:
            arm2_timing["start"] = time.monotonic()
            arm2_result["result"] = harness.bridge.dispatch(
                harness.capture_request("cap-contention"),
                deadline_ns=harness.deadline_ns(2000),
            )
            arm2_timing["end"] = time.monotonic()

        t2 = threading.Thread(target=arm2_capture)
        t2.start()
        assert appended.wait(timeout=10), "arm 2 capture never appended"
        # Held PAST the busy-retry horizon (busy_timeout=300 ms places the
        # final retry near 633 ms; 1.2 s is beyond it), so the dispatch-time
        # state is deterministic instead of riding SQLite sleep overshoot.
        over_holder = threading.Thread(target=hold_lock, args=(1.2,))
        over_holder.start()
        t2.join(timeout=30)
        # The arm-1 guard's mirror (refute F1): a dispatch that never
        # returned by the 30 s join is a HANG, not a deadline cut — the
        # dilated cut returns at real ~22 s, inside the join — so red
        # loudly by name instead of KeyErroring at the stamp line below.
        if "result" not in arm2_result:
            pytest.fail("arm 2 dispatch did not return within the 30 s join — hung, not cut")
        # Stamps BEFORE the asserts they diagnose (see the reference block).
        arm2_wall_ms = (arm2_timing["end"] - arm2_timing["start"]) * 1000
        print(
            f"arm-2 dispatch wall {arm2_wall_ms:.1f} ms (first append at"
            f" {(arm2_appends['first'] - arm2_timing['start']) * 1000:.1f} ms;"
            f" deadline literal 2000 ms on the same dilated services clock)"
        )
        result = arm2_result["result"]
        assert result.error is not None
        assert result.error.code is ErrorCode.RESOURCE_LIMIT
        assert result.error.dispatch_state is DispatchState.DISPATCHED
        # F3's honest dispatch-time shape: the row is NOT yet reclaimed and
        # the forensic record is NOT yet written (the epilogue's own abort
        # BEGIN contended too and was suppressed).
        staged_at_return = harness.store.connection.execute(
            "SELECT COUNT(*) FROM capture_staging WHERE state = 'staged'"
        ).fetchone()[0]
        forensic_at_return = harness.store.connection.execute(
            "SELECT COUNT(*) FROM evidence WHERE kind = ? AND content_ref_json LIKE ?",
            ("event_log", '%"cap-contention"%'),
        ).fetchone()[0]
        assert staged_at_return == 1
        assert forensic_at_return == 0
        over_holder.join(timeout=10)
        follow = harness.bridge.dispatch(
            OperationRequest.read("op-after", parameter="temp"),
            deadline_ns=harness.deadline_ns(2000),
        )
        assert follow.status is OperationStatus.OK  # the session survives
        harness.bridge.plugin_close()  # B15-iii's in-process retry
        staged_after_close = harness.store.connection.execute(
            "SELECT COUNT(*) FROM capture_staging WHERE state = 'staged'"
        ).fetchone()[0]
        forensic_after_close = harness.store.connection.execute(
            "SELECT COUNT(*) FROM evidence WHERE kind = ? AND content_ref_json LIKE ?",
            ("event_log", '%"cap-contention"%'),
        ).fetchone()[0]
        assert staged_after_close == 0  # reclamation is eventual — and real
        assert forensic_after_close == 1  # exactly one forensic record
    finally:
        harness.close()
