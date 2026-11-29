"""Single run worker: drains accepted runs one at a time (one active
controlling procedure), owns coordinator execution and state projection.

The worker is the queue half of the run seam: ``Operations.run_start``
accepts and enqueues; this thread executes. Per run it projects the queue
state (``accepted`` → ``running`` → ``terminal``) into ``run_states`` and
delegates execution to a coordinator built by ``build_run`` — Task 8 wires
the real ``RunCoordinator`` (spooling the binding-ref documents into a
run-scoped tmp dir, admitting them, constructing the sim plugins, hooking
retention); Task 5 tests inject a fake with the same public API.
``build_run`` receives the worker thread's OWN re-opened ``Store`` as its
fourth argument — sqlite3 connections are thread-affine, so the whole
coordinator stack (including any ``ContentStore`` built over it) must be
constructed and used on this thread.

sqlite3 connections are thread-affine, so the worker re-opens the store's
database on its own connection (WAL plus the store's busy timeout keep the
two writers serialised safely).
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from benchweave.content.store import ContentStore
from benchweave.control.clocking import SystemClock
from benchweave.control.coordinator import _CONTRACTS, finalize_poisoned_run
from benchweave.interfaces.operations import append_bench_event
from benchweave.state.store import Store

# D4 (interface-errata slice): worker-side operational context (the poison
# error class/text, retention-failure counts) rides the gateway log keyed
# by run id — the closed event def has no free-form channel, and §10
# excludes crash detail from the wire.
_LOG = logging.getLogger(__name__)


class RunWorker:
    """Drains the accepted-run queue FIFO; exactly one run is ever active.

    A job whose construction or execution raises is contained per job
    (Task 11 poison guard): the queue state closes terminal, and — since
    issue #513 — a judgeable poison first attempts a recovery-shaped
    terminal record (``outcome_unknown``, the poison line durable in its
    reasons; never over a record the run's own machinery already landed);
    when no record is judgeable, or the write fails, the projection alone
    closes terminal — honest ``outcome_unknown`` through the frozen
    contract. A ``run_changed`` event and a gateway-log ERROR line carry
    the failure (D4: the event pins the binding document; the error text
    rides the log), and the drain continues with the next queued run.
    Completion bookkeeping is contained the same way (issue #156): a
    projection or completion-emit failure on a successful run is logged
    and skipped — the durable run record, not the bench-stream
    projection, is the truth — and the drain continues.
    """

    def __init__(
        self,
        store: Store,
        content: ContentStore,
        *,
        build_run: Callable[[str, str, dict[str, Any], Store], Any],
        now_iso: Callable[[], str] | None = None,
        limits: dict[str, int] | None = None,
        contracts: Path = _CONTRACTS,
    ) -> None:
        self._store = store
        # ``content`` stays on the landed constructor surface; build_run
        # derives its ContentStore from the worker-thread Store it receives.
        del content
        self._build_run = build_run
        # Issue #513: the poison record judges and validates against the
        # SAME contracts the run factory admits through — app.py threads
        # its composition local, so a dev-head composition stays coherent.
        self._contracts = contracts
        self._now_iso = now_iso if now_iso is not None else SystemClock().now_iso
        # Task 6: retention window for drain-side bench events. None = the
        # worker appends untrimmed; the seam's next emit re-trims the stream
        # (worker slack is bounded at three events per completed run).
        self._emit_keep = limits["max_page_size"] * 10 if limits is not None else None
        self._queue: queue.Queue[tuple[str, str, dict[str, Any], str]] = queue.Queue()
        self._thread = threading.Thread(target=self._drain, name="stg-run-worker", daemon=True)
        self._stopping = threading.Event()
        # Issue #422 inc3 (record §3.3 step 3): the PICKUP GATE. Once set,
        # the drain loop stops dequeuing new jobs while letting the ACTIVE
        # job finish — the ordering the protective stop depends on: the
        # microsecond the active run ends, an ungated worker would pick up
        # the next queued run and start dispatching into a sweep (lane-1
        # F1's dual-writer terminalization race, the CTL-9 corruption
        # class). Gated, a queued job is requeued untouched and stays a
        # ghost for the scoped sweep.
        self._pickup_gated = threading.Event()
        self._done = 0
        self._submitted_count = 0
        self._active_lock = threading.Lock()
        self._active: tuple[str, Any] | None = None
        row = store.connection.execute("PRAGMA database_list").fetchone()
        if row is None or not row[2]:
            raise RuntimeError("run worker requires a file-backed store")
        self._db_path = str(row[2])

    def submit(
        self, run_id: str, principal_id: str, binding_ref: dict[str, Any], bench_id: str
    ) -> None:
        self._queue.put((run_id, principal_id, binding_ref, bench_id))
        self._submitted_count += 1

    @property
    def submitted(self) -> int:
        """Total :meth:`submit` calls — a deduped replay must never move it."""
        return self._submitted_count

    @property
    def done(self) -> int:
        """Jobs whose drain-side bookkeeping completed — the other half of
        the submitted/done pair the shutdown log reports, separating "the
        queue did not drain in bounds" from "the worker thread is gone"."""
        return self._done

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()

    def gate_pickup(self) -> None:
        """Enter don't-pick-up mode (issue #422 inc3, §3.3 step 3): stop
        dequeuing new jobs while letting the ACTIVE job finish. Jobs
        already queued are never taken; one in flight when the gate lands
        is requeued untouched — the ghost stays in the queue for the
        stop-time sweep, and ``join`` settles the ghost slots' unfinished
        bookkeeping at thread exit under the gate (G7: the requeue's
        ``put`` re-increments ``unfinished_tasks`` — ``get`` never
        decrements it, only ``task_done`` does — so the count is
        requeue-inflated until ``join`` drains it to match the truth)."""
        self._pickup_gated.set()

    @property
    def pickup_gated(self) -> bool:
        """True once :meth:`gate_pickup` has been called."""
        return self._pickup_gated.is_set()

    def wait_gated_exit(self, timeout: float) -> bool:
        """Wait until the drain thread has EXITED under the pickup gate —
        the "confirmed queue-empty under the gate" precondition the
        protective sweep needs before it may finalize ghosts (a live
        thread could otherwise still be between ``get`` and dispatch).
        True: exited. False: still alive at the deadline."""
        deadline = time.monotonic() + timeout
        while self._thread.is_alive():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True

    def join(self, timeout: float | None = None) -> bool:
        """Wait for the queue to drain. True: drained (and, after
        :meth:`stop`, the thread exited within bounds). False: the queue
        did not drain in bounds, or the worker thread is gone with work
        outstanding — nothing will ever drain it; hanging would be a lie.

        ``unfinished_tasks`` is the exact predicate ``queue.join()`` waits
        on; polling it lets the caller's timeout bound the whole join
        (``Queue.join`` accepts no timeout — in the old shape the queue
        wait was unbounded, so the caller's ``timeout`` only ever bounded
        the trailing thread join). Callers submit strictly before joining
        (tests submit then join; shutdown has stopped accepting first), so
        a concurrent submit racing this poll is not a reachable shape.

        ``timeout=None`` is the unbounded graceful shape for a LIVE worker
        — and its fallthrough is unbounded too: past the queue drain, if
        the fast path does not hold (:meth:`stop` not called, accounting
        not yet settled), the trailing ``thread.join(None)`` waits for a
        parked worker that only :meth:`stop` ever ends. No current caller
        passes ``None``; one that does must be prepared to wait forever.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if not self._thread.is_alive():
                if self._pickup_gated.is_set():
                    # G7: the drain thread exited under the pickup gate —
                    # the remaining unfinished slots are the stop-time
                    # sweep's ghosts (store-terminal, or disclosed for
                    # next-boot recovery), and this worker will never
                    # ``task_done`` them. Settle the queue's bookkeeping
                    # to match the truth — no job is mid-flight, nothing
                    # will ever drain — so the shutdown path does not log
                    # the false CTL-9 did-not-drain line over a stop that
                    # already finalized its ghosts.
                    while self._queue.unfinished_tasks:
                        self._queue.task_done()
                    break
                return False
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        if not self._stopping.is_set() and self._done == self._submitted_count:
            return True  # fast path: worker parked on its next poll
        if deadline is not None:
            timeout = max(0.0, deadline - time.monotonic())
        self._thread.join(timeout=timeout)
        return not self._thread.is_alive()

    def cancel(self, run_id: str, principal_id: str) -> None:
        """Forward a cancellation to the active coordinator when it owns the
        run (the coordinator API takes run and principal only — wrap, never
        fork its semantics). A queued-but-unstarted or finished run has no
        coordinator; the request is dropped and the run's own lifecycle
        decides the outcome (§5)."""
        with self._active_lock:
            active = self._active
        if active is not None and active[0] == run_id:
            active[1].cancel(run_id, principal_id)

    def _drain(self) -> None:
        store = Store.open(self._db_path)  # thread-affine connection
        try:
            self._drain_with(store)
        finally:
            # An explicit close, not GC-lifetime: a lingering connection keeps
            # the database files locked on Windows (scratch teardown, and the
            # at-rest commands' directory renames) until the cycle collector
            # happens to run.
            store.close()

    def _drain_with(self, store: Store) -> None:
        while True:
            try:
                job = self._queue.get(timeout=0.1)
            except queue.Empty:
                if self._stopping.is_set():
                    return  # queue drained; stop cleanly
                if self._pickup_gated.is_set():
                    # Gated with an empty queue: nothing will ever arrive
                    # (the stop flag refuses new submissions) — exit now.
                    return
                continue
            if self._pickup_gated.is_set():
                # §3.3 step 3: gated — requeue and exit. The job stays a
                # queued ghost for the stop-time sweep; ``get`` does not
                # touch ``unfinished_tasks`` and the requeue's ``put``
                # re-increments it, so the ghost's count is settled by
                # ``join`` at thread exit under the gate (G7 — the
                # comment this replaces claimed the put "balanced" the
                # get; it does not, ``task_done`` does).
                self._queue.put(job)
                return
            run_id, principal_id, binding_ref, bench_id = job
            try:
                store.put_run_state(run_id, bench_id, "running", self._now_iso())
                coordinator = self._build_run(run_id, principal_id, binding_ref, store)
                with self._active_lock:
                    self._active = (run_id, coordinator)
                try:
                    coordinator.start_run(run_id, principal_id)
                finally:
                    with self._active_lock:
                        self._active = None
            except BaseException as error:
                # Task 11 poison guard: one poisoned job must never kill the
                # worker (a dead thread hangs every later run). Truth stays
                # with the run's own lifecycle. Since issue #513 the DURABLE
                # record is attempted first — judgeable cohort only, never
                # over a record the run's own machinery already landed
                # (`_finish_run` re-raises a non-Exception pending AFTER
                # `finalize_run`, so this arm fires with a record present
                # whenever that shape escapes) — and when no record is
                # judgeable, or the write fails, the queue state alone
                # closes terminal and the projection reports
                # outcome_unknown: honest uncertainty, never a fabricated
                # outcome. Record BEFORE projection close — a crash between
                # the two leaves durable terminal + live projection, which
                # the next boot heals; the opposite window is unhealable.
                # The record attempt is itself contained (A07): evidence
                # storage is a dependency of neither the containment nor
                # the drain. The bench stream carries the state change (D4:
                # the event pins the run's binding document; the worker
                # error itself rides the gateway log), and the drain
                # continues. The emit is itself guarded: a raising call
                # inside the poison handler would defeat the guard.
                try:
                    finalize_poisoned_run(
                        store,
                        run_id,
                        error=error,
                        now=self._now_iso(),
                        contracts=self._contracts,
                    )
                except Exception:
                    _LOG.exception("run_worker poison record failed run_id=%s", run_id)
                try:
                    store.put_run_state(run_id, bench_id, "terminal", self._now_iso())
                except Exception:
                    # Same containment one line earlier (issue #156): a
                    # failing terminal projection must not defeat the
                    # poison guard either.
                    _LOG.exception("run_worker poison projection failed run_id=%s", run_id)
                _LOG.error(
                    "run_worker poison run_id=%s error=%s: %s",
                    run_id,
                    type(error).__name__,
                    error,
                )
                try:
                    append_bench_event(
                        store,
                        "run_changed",
                        bench_id,
                        run_id,
                        None,
                        keep=self._emit_keep,
                        now_iso=self._now_iso,
                    )
                except Exception:
                    _LOG.exception("run_worker poison emit failed run_id=%s", run_id)
            else:
                # Contained per job, symmetric with the poison guard's own
                # emit guard: no completion-bookkeeping failure may kill the
                # drain (issue #156 — an emit refusal used to strand every
                # queued run and hang shutdown). Catches Exception
                # (precedent width): a BaseException during completion
                # bookkeeping still ends the drain — stated residual.
                try:
                    store.put_run_state(run_id, bench_id, "terminal", self._now_iso())
                    self._emit_completion(store, coordinator, run_id, bench_id)
                except Exception:
                    _LOG.exception("run_worker completion close failed run_id=%s", run_id)
            finally:
                self._done += 1
                self._queue.task_done()

    def _emit_completion(self, store: Store, coordinator: Any, run_id: str, bench_id: str) -> None:
        """Task 6: honest drain-side bench events, appended on the worker's
        own (thread-affine) store. The durable terminal record decides the
        ``trip`` emission; the coordinator's monitor retention counter
        decides the single ``evidence_gap`` — neither is inferred from the
        in-memory return value."""
        run = store.get_run(run_id)
        terminal = run["terminal"] if run is not None else None
        append_bench_event(
            store,
            "run_changed",
            bench_id,
            run_id,
            None,
            keep=self._emit_keep,
            now_iso=self._now_iso,
        )
        if terminal is not None and str(terminal.get("outcome")) == "tripped":
            append_bench_event(
                store, "trip", bench_id, run_id, None, keep=self._emit_keep, now_iso=self._now_iso
            )
        monitor = getattr(coordinator, "monitor", None)
        failures = int(getattr(monitor, "retention_failures", 0)) if monitor else 0
        if failures > 0:
            _LOG.warning("evidence_gap run_id=%s retention_failures=%d", run_id, failures)
            append_bench_event(
                store,
                "evidence_gap",
                bench_id,
                run_id,
                None,
                keep=self._emit_keep,
                now_iso=self._now_iso,
            )
