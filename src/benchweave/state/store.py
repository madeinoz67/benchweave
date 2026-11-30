"""Durable run/lease/request/event state over SQLite (WP03).

Single-writer store: WAL journal, synchronous=FULL, explicit transactions.
Timestamps are caller-supplied (no clock reads); no device, network or
plugin I/O lives here. Sequence authorities (per-bench lease sequence,
per-stream event sequence) are assigned under BEGIN IMMEDIATE, which makes
them monotonic and gap-free by construction.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, overload

from benchweave.state.migrations import MIGRATIONS

#: The store's busy timeout (F12, issue #176 row B): the stock
#: ``sqlite3.connect`` default timeout restated as a pragma — a named
#: default, not a commissioned number. Commission a per-bench value from
#: qualification evidence through ``Store.open(busy_timeout_ms=...)``
#: (A02); the capture dispatch clamp and the abort-epilogue floor read
#: this same value, so one commissioning moves both row-B faces.
DEFAULT_BUSY_TIMEOUT_MS = 5000

#: The commissioning knob's upper bound: SQLite stores the pragma as a
#: C int, and a value above 2^31−1 silently converts to 0 — the busy
#: handler disabled exactly when the operator asked for the most
#: patience. Refused at open (lane-1 F2, final fold).
_BUSY_TIMEOUT_MS_MAX = 2**31 - 1

#: The change projection every change read returns (``get_change`` and the
#: per-bench enumeration), so a column added to one read is added to both.
_CHANGE_SELECT = (
    "SELECT change_id, bench_id, kind, target_ref_json, expected_generation,"
    " reason, state, reasons_json, created_at, updated_at FROM changes"
)

#: The reconciliation projection both reconciliation reads return (by change
#: id and by request key), so a column added to one is added to both.
_RECONCILIATION_SELECT = (
    "SELECT change_id, request_key, body_sha256, reason, evidence_ref_json,"
    " reconciled_by, approver_principal, reconciled_at FROM change_reconciliations"
)


class Duplicate(Exception):
    """Idempotent replay: same key, same body, already accepted."""


class Conflict(Exception):
    """Same key, different body: not a replay, a client bug or a race."""


class LeaseNotActive(ValueError):
    """A lease operation targeted a sequence that is not active."""


@dataclass(frozen=True)
class AcceptResult:
    """The §9 idempotency verdict: ``outcome`` is ``"accepted"`` on first
    sight or ``"duplicate"`` on a byte-identical replay; ``run_id`` is the
    id the key resolves to either way."""

    outcome: str  # "accepted" | "duplicate"
    run_id: str


@dataclass(frozen=True)
class Lease:
    """One immutable row of a bench's lease ledger, at its store-assigned
    gap-free ``sequence``; ``state`` is ``"active"`` or ``"released"`` as
    stored (a consumed lease records ``released`` too — see
    ``Store.consume_lease``)."""

    lease_id: str
    bench_id: str
    sequence: int
    holder: str
    expires_at: str
    state: str


def accept_result(result: AcceptResult) -> str:
    """The outcome string alone, for callers that branch on nothing else."""
    return result.outcome


class Store:
    """Single-writer: SQLite permits one writer; every write serialises through
    this store's connection. Callers must never open a second write path."""

    def __init__(
        self, connection: sqlite3.Connection, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS
    ) -> None:
        self._conn = connection
        self._busy_timeout_ms = busy_timeout_ms

    @property
    def connection(self) -> sqlite3.Connection:
        """The single writer connection (shared with ContentStore, WP07)."""
        return self._conn

    @property
    def open_busy_timeout_ms(self) -> int:
        """The busy timeout ``Store.open`` commissioned on this
        connection — the default the busy-timeout window restores to and
        the value the capture clamp and the abort-epilogue floor read
        (row B). The pragma's LIVE value differs from this only inside an
        open ``busy_timeout_window``."""
        return self._busy_timeout_ms

    # --- lifecycle ---------------------------------------------------------

    @classmethod
    def open(
        cls,
        path: str | Path,
        *,
        check_same_thread: bool = True,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    ) -> Store:
        """Open (or create) the database at ``path`` and bring it to the
        current schema: WAL, synchronous=FULL and the busy timeout are set
        first, then every pending migration is applied, each under its own
        BEGIN IMMEDIATE (a failed migration rolls back whole).

        ``busy_timeout_ms`` is the commissioning knob (row B / A02): the
        stock sqlite3 default by default, a per-bench value from
        qualification evidence when the bench demands one. The upper
        bound is the sqlite C-int range: above 2^31−1 SQLite silently
        converts the pragma to 0 — the busy handler DISABLED while this
        class's property would keep reporting the commissioned number —
        the readback-vs-pragma lie the guard exists to prevent."""
        if busy_timeout_ms < 0:
            raise ValueError(f"busy_timeout_ms must be >= 0, got {busy_timeout_ms}")
        if busy_timeout_ms > _BUSY_TIMEOUT_MS_MAX:
            raise ValueError(
                f"busy_timeout_ms must be <= {_BUSY_TIMEOUT_MS_MAX} (the sqlite "
                "C-int bound; above it SQLite disables the busy handler while the "
                f"property reports the commissioned value), got {busy_timeout_ms}"
            )
        # ``check_same_thread=False`` is the ASGI-app posture (WP07 Task 8):
        # the gateway serves from the event-loop thread while the store was
        # opened on the caller's thread; usage stays serialised by design
        # (single serving loop + the app write gate + WAL busy timeout), and
        # the run worker keeps its own thread-affine connection.
        connection = sqlite3.connect(
            str(path), isolation_level=None, check_same_thread=check_same_thread
        )
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        store = cls(connection, busy_timeout_ms=busy_timeout_ms)
        store._apply_migrations()
        return store

    @contextmanager
    def busy_timeout_window(self, ms: int) -> Iterator[None]:
        """A guarded temporary busy-timeout window (issue #176 row B).

        Sets ``PRAGMA busy_timeout`` to ``ms`` on entry and restores, on
        every exit path, the value in force at entry — the ``Store.open``
        default when no window is already open (the clamp and the
        epilogue floor nest inside one dispatch). The store reads NO
        clock (STO-1 unamended): the caller computes the ms it hands down
        from the injected monotonic. Runs on the store's single writer
        thread only — the pragma is per-connection, and the one-writer
        discipline is what makes the restore trustworthy.

        Leak discipline note: the restore covers returns, exceptions and
        generator closes driven through the with-protocol; it cannot
        cover a thread killed mid-window (the connection dies with it).
        """
        row = self._conn.execute("PRAGMA busy_timeout").fetchone()
        previous = int(row[0])
        self._conn.execute(f"PRAGMA busy_timeout={int(ms)}")
        try:
            yield
        finally:
            self._conn.execute(f"PRAGMA busy_timeout={previous}")

    def close(self) -> None:
        """Close the underlying connection; the store is unusable after."""
        self._conn.close()

    def _apply_migrations(self) -> None:
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        # B6: refuse-newer guard. A database written by a newer gateway
        # (on-disk MAX(version) above the newest known migration) would
        # otherwise open as silently "migrated", lying about its schema;
        # v5 makes downgrade reachable for the first time and the family
        # has paid for silent downgrade twice.
        on_disk = int(
            self._conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] or 0
        )
        if on_disk > MIGRATIONS[-1].version:
            raise RuntimeError(
                f"refuse_newer_schema: on-disk schema version {on_disk} is newer "
                f"than the newest known migration ({MIGRATIONS[-1].version}); "
                "downgrade is refused — run a gateway version that knows this "
                "schema before opening this database"
            )
        for migration in MIGRATIONS:
            applied = self._conn.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE version = ?", (migration.version,)
            ).fetchone()[0]
            if applied:
                continue
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in migration.statements:
                    self._conn.execute(statement)
                self._conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (migration.version, "applied-by-migration"),
                )
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def schema_version(self) -> int:
        """The highest applied migration version (0 on a virgin database)."""
        row = self._conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        return int(row[0] or 0)

    # --- request idempotency -------------------------------------------------

    def accept_request(self, key: str, body_sha256: str, run_id: str, now: str) -> AcceptResult:
        """File an idempotency key under BEGIN IMMEDIATE (§9): first sight
        inserts the row and returns ``accepted`` with the caller's
        ``run_id``; a byte-identical replay (same ``body_sha256``) returns
        ``duplicate`` carrying the ORIGINALLY filed run id; the same key
        with a different body raises ``Conflict`` and files nothing."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._conn.execute(
                "SELECT body_sha256, run_id FROM requests WHERE idempotency_key = ?", (key,)
            ).fetchone()
            if row is not None:
                self._conn.execute("ROLLBACK")
                if row[0] == body_sha256:
                    return AcceptResult(outcome="duplicate", run_id=row[1])
                raise Conflict(f"idempotency key {key!r} reused with a different body")
            self._conn.execute(
                "INSERT INTO requests (idempotency_key, body_sha256, run_id, accepted_at)"
                " VALUES (?, ?, ?, ?)",
                (key, body_sha256, run_id, now),
            )
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        return AcceptResult(outcome="accepted", run_id=run_id)

    def find_request(self, key: str) -> dict[str, Any] | None:
        """The filed request row for ``key``, or None when never accepted."""
        row = self._conn.execute(
            "SELECT idempotency_key, body_sha256, run_id, accepted_at"
            " FROM requests WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        return {
            "idempotency_key": row[0],
            "body_sha256": row[1],
            "run_id": row[2],
            "accepted_at": row[3],
        }

    def reconcile_dangling_requests(self) -> list[str]:
        """Purge §9 RUN-request keys whose run never materialized (D13).

        ``accept_request`` and ``create_run`` are two transactions: a
        process death between them files a key that points at no run, and
        every same-body replay then resolves the key and fails on the
        ghost — a permanent wedge. This sweep (the store leg of the app
        lifespan's recovery entrypoint, alongside
        ``RunCoordinator.recover_interrupted``) deletes exactly those RUN
        keys: the anti-join must resolve in EVERY durable table the one
        ``requests`` store serves — a ``change_submit`` key's ``run_id``
        column holds a CHANGE id (change ids are not run ids and never
        become them), and a ``lease_renew`` key's holds the LEASE id
        (renewal re-issues the same identity at a new sequence, so a
        lease row has existed since creation — a renewal key is never
        dangling), so keys that resolve in ``changes`` or ``leases`` are
        healthy and keep their replay protection, as do run keys whose
        run row exists, live or tombstoned. Idempotent by construction;
        returns the purged keys.
        """
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            rows = self._conn.execute(
                "SELECT requests.idempotency_key FROM requests"
                " LEFT JOIN runs ON runs.run_id = requests.run_id"
                " LEFT JOIN changes ON changes.change_id = requests.run_id"
                " LEFT JOIN leases ON leases.lease_id = requests.run_id"
                " WHERE runs.run_id IS NULL AND changes.change_id IS NULL"
                " AND leases.lease_id IS NULL"
            ).fetchall()
            keys = [str(row[0]) for row in rows]
            for key in keys:
                self._conn.execute("DELETE FROM requests WHERE idempotency_key = ?", (key,))
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        return keys

    # --- runs -----------------------------------------------------------------

    def create_run(self, run_id: str, binding: dict[str, Any], principal_id: str, now: str) -> None:
        """Insert the run row (binding stored as canonical sorted-key JSON).

        ``ValueError`` when the id already exists — live or tombstoned:
        run ids are never reusable, so a tombstone burns the id forever.
        """
        existing = self._conn.execute(
            "SELECT tombstoned FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if existing is not None:
            if existing[0]:
                raise ValueError(f"run {run_id!r} is tombstoned; ids are never reusable")
            raise ValueError(f"run {run_id!r} already exists")
        self._conn.execute("BEGIN IMMEDIATE")
        self._conn.execute(
            "INSERT INTO runs (run_id, binding_json, principal_id, started_at) VALUES (?, ?, ?, ?)",
            (run_id, json.dumps(binding, sort_keys=True), principal_id, now),
        )
        self._conn.execute("COMMIT")

    def set_run_authority(self, run_id: str, authority: str) -> None:
        """Record whether the run's authority came from a lease ("lease") or
        the gateway ("gateway") — D9 lease-authority modeling; WP08 Task 3
        consumes the field for commissioned takeover."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            cursor = self._conn.execute(
                "UPDATE runs SET authority = ? WHERE run_id = ?", (authority, run_id)
            )
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise
        if cursor.rowcount != 1:
            self._conn.execute("ROLLBACK")
            raise ValueError(f"run {run_id!r} not found")
        self._conn.execute("COMMIT")

    def finalize_run(self, run_id: str, terminal: dict[str, Any]) -> None:
        """Stamp the terminal envelope onto a live run; ``ValueError`` when
        the run is unknown or tombstoned."""
        cursor = self._conn.execute(
            "UPDATE runs SET terminal_json = ? WHERE run_id = ? AND tombstoned = 0",
            (json.dumps(terminal, sort_keys=True), run_id),
        )
        if cursor.rowcount != 1:
            raise ValueError(f"run {run_id!r} not found or tombstoned")

    def delete_run(self, run_id: str, now: str) -> None:
        """Tombstone a run — soft delete: the row stays, the id stays
        burned (``create_run`` refuses it forever). ``ValueError`` when the
        run is unknown or already tombstoned."""
        cursor = self._conn.execute(
            "UPDATE runs SET tombstoned = 1, tombstoned_at = ? WHERE run_id = ? AND tombstoned = 0",
            (now, run_id),
        )
        if cursor.rowcount != 1:
            raise ValueError(f"run {run_id!r} not found or already tombstoned")

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """The full run row (binding/terminal JSON decoded, tombstones
        included), or None when the id was never created."""
        row = self._conn.execute(
            "SELECT binding_json, principal_id, started_at, terminal_json, tombstoned,"
            " tombstoned_at, authority FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "run_id": run_id,
            "binding": json.loads(row[0]),
            "principal_id": row[1],
            "started_at": row[2],
            "terminal": json.loads(row[3]) if row[3] is not None else None,
            "tombstoned": bool(row[4]),
            "tombstoned_at": row[5],
            # D9 lease-authority modeling (WP08 Task 2): "lease" | "gateway".
            "authority": str(row[6]),
        }

    # --- leases -----------------------------------------------------------------

    def next_lease(self, bench_id: str, lease_id: str, holder: str, expires_at: str) -> Lease:
        """Issue the bench's next lease at MAX(sequence)+1 under BEGIN
        IMMEDIATE — the per-bench sequence authority: assignment inside the
        write transaction is what makes lease sequences monotonic and
        gap-free. Returns the row just written, state ``active``."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._conn.execute(
                "SELECT MAX(sequence) FROM leases WHERE bench_id = ?", (bench_id,)
            ).fetchone()
            sequence = int(row[0] or 0) + 1
            self._conn.execute(
                "INSERT INTO leases (bench_id, sequence, lease_id, holder, expires_at, state)"
                " VALUES (?, ?, ?, ?, ?, 'active')",
                (bench_id, sequence, lease_id, holder, expires_at),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        return Lease(
            lease_id=lease_id,
            bench_id=bench_id,
            sequence=sequence,
            holder=holder,
            expires_at=expires_at,
            state="active",
        )

    def release_lease(self, bench_id: str, sequence: int, now: str) -> None:
        """Release an active lease (the holder returns the bench)."""
        self._close_lease(bench_id, sequence, now)

    def consume_lease(self, bench_id: str, sequence: int, now: str) -> None:
        """Consume an active lease for a commissioned takeover (D12).

        The interface lease-state enum is closed (active | released |
        expired), so consumption records ``released`` like a holder
        release; what distinguishes it is the audit trail — the
        ``authority_changed`` bench event and the commissioned run's
        ``authority='lease'`` row. A consumed lease can never authorize a
        second takeover: the seam's takeover validation accepts only an
        ACTIVE row, and this guarded transition (exact bench + sequence,
        active-only, under the store's one-writer discipline) is the
        single write that closes one.
        """
        self._close_lease(bench_id, sequence, now)

    def _close_lease(self, bench_id: str, sequence: int, now: str) -> None:
        """The ONE guarded active→released transition (D13 hygiene fold):
        both a holder release and a commissioned consumption close the
        lease the same way — exact bench + sequence, active-only, the
        close time stamped into ``expires_at`` — so the two public
        methods can never drift apart."""
        cursor = self._conn.execute(
            "UPDATE leases SET state = 'released', expires_at = ? "
            "WHERE bench_id = ? AND sequence = ? AND state = 'active'",
            (now, bench_id, sequence),
        )
        if cursor.rowcount != 1:
            raise LeaseNotActive(f"no active lease {sequence} on bench {bench_id!r}")

    def get_active_lease(self, bench_id: str) -> Lease | None:
        """The bench's active lease at the highest sequence, or None when
        the bench is unheld."""
        row = self._conn.execute(
            "SELECT lease_id, bench_id, sequence, holder, expires_at, state"
            " FROM leases WHERE bench_id = ? AND state = 'active'"
            " ORDER BY sequence DESC LIMIT 1",
            (bench_id,),
        ).fetchone()
        if row is None:
            return None
        return Lease(
            lease_id=row[0],
            bench_id=row[1],
            sequence=row[2],
            holder=row[3],
            expires_at=row[4],
            state=row[5],
        )

    def list_leases(self, bench_id: str) -> list[Lease]:
        """The bench's whole lease ledger in sequence order, closed rows
        included — leases are history, never deleted."""
        rows = self._conn.execute(
            "SELECT lease_id, bench_id, sequence, holder, expires_at, state"
            " FROM leases WHERE bench_id = ? ORDER BY sequence",
            (bench_id,),
        ).fetchall()
        return [
            Lease(
                lease_id=row[0],
                bench_id=row[1],
                sequence=row[2],
                holder=row[3],
                expires_at=row[4],
                state=row[5],
            )
            for row in rows
        ]

    # --- events -------------------------------------------------------------------

    def append_event(self, stream_id: str, event: dict[str, Any]) -> int:
        """Append to a stream at MAX(sequence)+1 under BEGIN IMMEDIATE (the
        per-stream sequence authority). The assigned sequence is stamped
        into the stored envelope as a decimal string and returned."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._conn.execute(
                "SELECT MAX(sequence) FROM events WHERE stream_id = ?", (stream_id,)
            ).fetchone()
            sequence = int(row[0] or 0) + 1
            envelope = dict(event)
            envelope["sequence"] = str(sequence)
            self._conn.execute(
                "INSERT INTO events (stream_id, sequence, event_json) VALUES (?, ?, ?)",
                (stream_id, sequence, json.dumps(envelope, sort_keys=True)),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        return sequence

    def read_events(self, stream_id: str) -> list[dict[str, Any]]:
        """The whole stream in sequence order, envelopes decoded."""
        rows = self._conn.execute(
            "SELECT event_json FROM events WHERE stream_id = ? ORDER BY sequence",
            (stream_id,),
        ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def read_events_after(
        self, stream_id: str, after: str | None, limit: int
    ) -> list[dict[str, Any]]:
        """Windowed read for cursor paging: the ``limit`` events after
        sequence ``after`` (whole-stream head when ``after`` is None),
        ordered — no silent reordering, no silent truncation beyond limit."""
        if after is None:
            rows = self._conn.execute(
                "SELECT event_json FROM events WHERE stream_id = ? ORDER BY sequence LIMIT ?",
                (stream_id, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT event_json FROM events WHERE stream_id = ? AND sequence > ?"
                " ORDER BY sequence LIMIT ?",
                (stream_id, int(after), limit),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def stream_watermarks(self, stream_id: str) -> tuple[str | None, str | None]:
        """(oldest, current) sequence as decimal strings; (None, None) when
        the stream is empty — retention arithmetic needs both bounds."""
        row = self._conn.execute(
            "SELECT MIN(sequence), MAX(sequence) FROM events WHERE stream_id = ?",
            (stream_id,),
        ).fetchone()
        if row is None or row[0] is None:
            return None, None
        return str(row[0]), str(row[1])

    def trim_stream(self, stream_id: str, keep: int) -> int:
        """Delete the oldest events beyond ``keep``; return the deleted
        count. Trimming is the only event deletion, and callers surface it
        as ``cursor_expired`` — never silent truncation."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            cursor = self._conn.execute(
                "SELECT sequence FROM events WHERE stream_id = ? ORDER BY sequence DESC"
                " LIMIT 1 OFFSET ?",
                (stream_id, keep - 1),
            ).fetchone()
            if cursor is None:
                self._conn.execute("ROLLBACK")
                return 0
            deleted = self._conn.execute(
                "DELETE FROM events WHERE stream_id = ? AND sequence < ?",
                (stream_id, cursor[0]),
            ).rowcount
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        return int(deleted)

    # --- generation authority (WP07) -----------------------------------------

    def current_generation(self, bench_id: str) -> int:
        """The bench's generation (0 before the first bump) — the fence
        value admin changes and run starts compare against."""
        row = self._conn.execute(
            "SELECT generation FROM generations WHERE bench_id = ?", (bench_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    @overload
    def bump_generation(self, bench_id: str, now: str) -> int: ...

    @overload
    def bump_generation(
        self, bench_id: str, now: str, *, expected_generation: int
    ) -> int | None: ...

    def bump_generation(
        self, bench_id: str, now: str, *, expected_generation: int | None = None
    ) -> int | None:
        """Advance the bench's generation by one under BEGIN IMMEDIATE and
        return the new value (1 on the first bump). Read-then-write inside
        the transaction — the check-then-act callers must still serialise
        through the app's write gate.

        ``expected_generation`` makes the bump itself a compare-and-swap
        (the G4 foldref CAS): when the bench's current generation is not
        the expected value, NOTHING is written and the answer is ``None``
        — the caller composes its conflict refusal. This closes the
        two-writer window change_apply's upfront fence cannot (two
        applies both passing the fence while the change is still
        ``proposed`` would both bump); the gate remains the app's
        discipline for every other check-then-act caller, which is why
        the default form is unchanged for them."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._conn.execute(
                "SELECT generation FROM generations WHERE bench_id = ?", (bench_id,)
            ).fetchone()
            current = int(row[0]) if row else 0
            if expected_generation is not None and expected_generation != current:
                self._conn.execute("ROLLBACK")
                return None
            generation = current + 1
            self._conn.execute(
                "INSERT INTO generations (bench_id, generation, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(bench_id) DO UPDATE SET generation = excluded.generation, "
                "updated_at = excluded.updated_at",
                (bench_id, generation, now),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        return generation

    # --- bench inventory (WP07) --------------------------------------------------

    def put_bench(
        self,
        bench_id: str,
        generation: int,
        qualification: str,
        configuration_json: str,
        licence: str,
        now: str,
    ) -> None:
        """Upsert the bench inventory row — whole-row replace keyed on
        ``bench_id``; the caller supplies the generation (the authority is
        ``bump_generation``, not this table)."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "INSERT INTO benches (bench_id, generation, qualification, configuration_json,"
                " licence, updated_at) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(bench_id) DO UPDATE SET generation = excluded.generation,"
                " qualification = excluded.qualification,"
                " configuration_json = excluded.configuration_json,"
                " licence = excluded.licence, updated_at = excluded.updated_at",
                (bench_id, generation, qualification, configuration_json, licence, now),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def get_bench(self, bench_id: str) -> dict[str, Any] | None:
        """The bench inventory row, or None when unknown. JSON columns come
        back raw — the projection layer owns decoding."""
        row = self._conn.execute(
            "SELECT bench_id, generation, qualification, configuration_json, licence, updated_at"
            " FROM benches WHERE bench_id = ?",
            (bench_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "bench_id": row[0],
            "generation": int(row[1]),
            "qualification": row[2],
            "configuration_json": row[3],
            "licence": row[4],
            "updated_at": row[5],
        }

    def list_benches(self, limit: int, offset: int) -> tuple[list[dict[str, Any]], bool]:
        """One page of benches ordered by id: ``(items, has_more)``. The
        ``limit + 1`` overfetch makes ``has_more`` exact without a COUNT;
        callers clamp ``limit`` — SQLite reads a negative LIMIT as
        unlimited."""
        rows = self._conn.execute(
            "SELECT bench_id, generation, qualification, configuration_json, licence, updated_at"
            " FROM benches ORDER BY bench_id LIMIT ? OFFSET ?",
            (limit + 1, offset),
        ).fetchall()
        has_more = len(rows) > limit
        items = [
            {
                "bench_id": row[0],
                "generation": int(row[1]),
                "qualification": row[2],
                "configuration_json": row[3],
                "licence": row[4],
                "updated_at": row[5],
            }
            for row in rows[:limit]
        ]
        return items, has_more

    # --- device inventory (WP07) -----------------------------------------------------

    def put_device(
        self,
        device_id: str,
        bench_id: str,
        generation: int,
        profiles_json: str,
        descriptor_json: str,
        identity_state: str,
        licence: str,
        now: str,
        acknowledgement_json: str | None = None,
    ) -> None:
        """Upsert the device inventory row — whole-row replace keyed on
        ``device_id`` (a re-put may re-home the device to another bench).
        ``acknowledgement_json`` is the admission record's persisted
        operator acknowledgement (issue #219, D11): the acknowledgement
        record this load ran behind, or None — whole-row replace means a
        withdrawn acknowledgement does not linger on the next re-put."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "INSERT INTO devices (device_id, bench_id, generation, profiles_json,"
                " descriptor_json, identity_state, licence, updated_at,"
                " acknowledgement_json)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(device_id) DO UPDATE SET bench_id = excluded.bench_id,"
                " generation = excluded.generation, profiles_json = excluded.profiles_json,"
                " descriptor_json = excluded.descriptor_json,"
                " identity_state = excluded.identity_state, licence = excluded.licence,"
                " updated_at = excluded.updated_at,"
                " acknowledgement_json = excluded.acknowledgement_json",
                (
                    device_id,
                    bench_id,
                    generation,
                    profiles_json,
                    descriptor_json,
                    identity_state,
                    licence,
                    now,
                    acknowledgement_json,
                ),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def get_device(self, device_id: str) -> dict[str, Any] | None:
        """The device inventory row, or None when unknown. JSON columns
        come back raw — the projection layer owns decoding."""
        row = self._conn.execute(
            "SELECT device_id, bench_id, generation, profiles_json, descriptor_json,"
            " identity_state, licence, updated_at, acknowledgement_json"
            " FROM devices WHERE device_id = ?",
            (device_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "device_id": row[0],
            "bench_id": row[1],
            "generation": int(row[2]),
            "profiles_json": row[3],
            "descriptor_json": row[4],
            "identity_state": row[5],
            "licence": row[6],
            "updated_at": row[7],
            "acknowledgement_json": row[8],
        }

    def list_devices(
        self, bench_id: str, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], bool]:
        """One page of a bench's devices ordered by id: ``(items,
        has_more)`` via the same ``limit + 1`` overfetch as
        ``list_benches``."""
        rows = self._conn.execute(
            "SELECT device_id, bench_id, generation, profiles_json, descriptor_json,"
            " identity_state, licence, updated_at, acknowledgement_json"
            " FROM devices WHERE bench_id = ?"
            " ORDER BY device_id LIMIT ? OFFSET ?",
            (bench_id, limit + 1, offset),
        ).fetchall()
        has_more = len(rows) > limit
        items = [
            {
                "device_id": row[0],
                "bench_id": row[1],
                "generation": int(row[2]),
                "profiles_json": row[3],
                "descriptor_json": row[4],
                "identity_state": row[5],
                "licence": row[6],
                "updated_at": row[7],
                "acknowledgement_json": row[8],
            }
            for row in rows[:limit]
        ]
        return items, has_more

    def device_descriptor_digests(self) -> frozenset[str]:
        """Digests of every admitted device's raw descriptor bytes — the
        CON-10 projection join's key set, served for the interface-0.1.1
        origin twin (row 5, issue #450: a document whose sha256 equals an
        admitted device's descriptor digest classifies plugin). The digest
        is computed over the stored text exactly as ``_device_projection``
        computes it; the device inventory is bench-scale, so the read-path
        scan is honest and un-cached (a cache would serve a stale origin
        kind after an in-process admission)."""
        rows = self._conn.execute("SELECT descriptor_json FROM devices").fetchall()
        return frozenset(hashlib.sha256(str(row[0]).encode()).hexdigest() for row in rows)

    # --- run-state projection (WP07) ---------------------------------------------

    def put_run_state(self, run_id: str, bench_id: str, state: str, now: str) -> None:
        """Upsert the run's queue-state projection; every overwrite
        advances ``revision`` by one (first put is revision 1), so readers
        can order updates without timestamps."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "INSERT INTO run_states (run_id, bench_id, state, revision, updated_at)"
                " VALUES (?, ?, ?, 1, ?)"
                " ON CONFLICT(run_id) DO UPDATE SET bench_id = excluded.bench_id,"
                " state = excluded.state, revision = revision + 1,"
                " updated_at = excluded.updated_at",
                (run_id, bench_id, state, now),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def get_run_state(self, run_id: str) -> dict[str, Any] | None:
        """The run's queue-state row, or None when never projected."""
        row = self._conn.execute(
            "SELECT run_id, bench_id, state, revision, updated_at FROM run_states WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "run_id": row[0],
            "bench_id": row[1],
            "state": row[2],
            "revision": int(row[3]),
            "updated_at": row[4],
        }

    def list_run_states(self, bench_id: str) -> list[dict[str, Any]]:
        """Every queue-state row for one bench, ordered by run id.

        The store has no other per-bench run view, so the seam's §5 busy
        oracle derives bench activity from these rows (D9): a run owns its
        bench from acceptance until its state closes terminal. Read-only.
        """
        rows = self._conn.execute(
            "SELECT run_id, bench_id, state, revision, updated_at FROM run_states"
            " WHERE bench_id = ? ORDER BY run_id",
            (bench_id,),
        ).fetchall()
        return [
            {
                "run_id": row[0],
                "bench_id": row[1],
                "state": row[2],
                "revision": int(row[3]),
                "updated_at": row[4],
            }
            for row in rows
        ]

    # --- admin change records (WP07) ------------------------------------------------

    def put_change(
        self,
        change_id: str,
        bench_id: str,
        kind: str,
        target_ref_json: str,
        expected_generation: int,
        reason: str,
        now: str,
    ) -> None:
        """File a new admin change record in state ``proposed`` with an
        empty reasons list; ``expected_generation`` is the fence the later
        apply compares against."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "INSERT INTO changes (change_id, bench_id, kind, target_ref_json,"
                " expected_generation, reason, state, reasons_json, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'proposed', '[]', ?, ?)",
                (change_id, bench_id, kind, target_ref_json, expected_generation, reason, now, now),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def _change_from_row(self, row: tuple[Any, ...]) -> dict[str, Any]:
        """The change projection both change reads share, so a field added
        to one is added to the other by construction."""
        return {
            "change_id": row[0],
            "bench_id": row[1],
            "kind": row[2],
            "target_ref_json": row[3],
            "expected_generation": int(row[4]),
            "reason": row[5],
            "state": row[6],
            "reasons": json.loads(row[7]),
            "created_at": row[8],
            "updated_at": row[9],
        }

    def get_change(self, change_id: str) -> dict[str, Any] | None:
        """The change record (reasons decoded), or None when unknown."""
        row = self._conn.execute(_CHANGE_SELECT + " WHERE change_id = ?", (change_id,)).fetchone()
        if row is None:
            return None
        return self._change_from_row(row)

    def list_changes(
        self,
        bench_id: str,
        *,
        states: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        """Every admin change filed against ``bench_id``, oldest first.

        ``states`` filters by the four-state vocabulary; ``None`` returns
        every state, and an empty tuple returns no rows (the gate's
        question "which records are unresolved?" has an empty answer when
        it names no state). Rows are ordered by the authoritative
        ``(created_at, change_id)`` — the order the seam gate names its
        oldest blocker in — and served by
        ``idx_changes_bench_state_created`` (migration v9)."""
        if states is not None and not states:
            return []
        order = " ORDER BY created_at, change_id"
        params: list[Any] = [bench_id]
        if states is None:
            sql = _CHANGE_SELECT + " WHERE bench_id = ?" + order
        else:
            # Only the `?` run is interpolated; every value is a bound
            # parameter, so the query text has no caller-controlled bytes.
            placeholders = ", ".join("?" * len(states))
            sql = _CHANGE_SELECT + f" WHERE bench_id = ? AND state IN ({placeholders})" + order
            params.extend(states)
        return [self._change_from_row(row) for row in self._conn.execute(sql, params).fetchall()]

    def set_change_state(
        self,
        change_id: str,
        state: str,
        reasons: list[str],
        now: str,
        *,
        only_if_state: str | None = None,
    ) -> bool:
        """Move a change record to ``state`` and replace its audit
        ``reasons``; ``ValueError`` when the change id is unknown.

        ``only_if_state`` makes the write state-conditional (the G4
        foldref CAS): the UPDATE carries ``AND state = ?`` and the answer
        is ``False`` — not an exception — when zero rows matched, so a
        record that already left ``only_if_state`` is unwritable by
        construction, regardless of how two writers interleave. The
        guarded form does not distinguish "no such change" from "state
        moved" (both are zero rows); the outcome recorder that uses it
        pre-reads existence, and a change that never existed has no
        terminal record to protect. The unguarded form (the default) is
        unchanged: it raises ``ValueError`` on an unknown id."""
        if only_if_state is None:
            cursor = self._conn.execute(
                "UPDATE changes SET state = ?, reasons_json = ?, updated_at = ?"
                " WHERE change_id = ?",
                (state, json.dumps(reasons), now, change_id),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"change {change_id!r} not found")
            return True
        cursor = self._conn.execute(
            "UPDATE changes SET state = ?, reasons_json = ?, updated_at = ?"
            " WHERE change_id = ? AND state = ?",
            (state, json.dumps(reasons), now, change_id, only_if_state),
        )
        return cursor.rowcount == 1

    # --- change reconciliation read + control reservation (issue #696 w2) -----------

    def _reconciliation_from_row(self, row: tuple[Any, ...] | None) -> dict[str, Any] | None:
        """The reconciliation projection both reads share, so a column added
        to one is added to the other by construction."""
        if row is None:
            return None
        return {
            "change_id": row[0],
            "request_key": row[1],
            "body_sha256": row[2],
            "reason": row[3],
            "evidence_ref_json": row[4],
            "reconciled_by": row[5],
            "approver_principal": row[6],
            "reconciled_at": row[7],
        }

    def get_change_reconciliation(self, change_id: str) -> dict[str, Any] | None:
        """The append-only reconciliation row for a terminal change, or None.

        A reconciled record stops inhibiting without its original state or
        reasons being rewritten. The write half is ``reconcile_change``."""
        row = self._conn.execute(
            _RECONCILIATION_SELECT + " WHERE change_id = ?", (change_id,)
        ).fetchone()
        return self._reconciliation_from_row(row)

    def find_change_reconciliation(self, request_key: str) -> dict[str, Any] | None:
        """The reconciliation row filed under ``request_key``, or None.

        The governed ``change_reconcile`` operation reads this before it
        revalidates approval freshness: a replay of the original request
        (same key, same body digest) returns the original projection; the
        same key with another body is a conflict."""
        row = self._conn.execute(
            _RECONCILIATION_SELECT + " WHERE request_key = ?", (request_key,)
        ).fetchone()
        return self._reconciliation_from_row(row)

    def reconcile_change(
        self,
        change_id: str,
        request_key: str,
        body_sha256: str,
        reason: str,
        evidence_ref_json: str,
        reconciled_by: str,
        approver_principal: str,
        now: str,
        *,
        expected_generation: int | None = None,
    ) -> AcceptResult:
        """Commit one append-only reconciliation and its idempotency key in
        ONE transaction (ADR 0395).

        The target change must exist and be terminal (``failed``/``unknown``);
        the request key must be fresh or a byte-identical replay. A replay
        returns ``duplicate`` carrying the originally filed change id and
        writes nothing. A reused key with a different body, an already
        reconciled change, or (when supplied) a bench generation that moved
        since the approval was minted raises ``Conflict``; an unknown or
        non-terminal change raises ``ValueError``. The key and the row commit
        together, so a crash between the two inserts leaves neither. The
        original change row is never touched."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            prior = self._conn.execute(
                "SELECT body_sha256, run_id FROM requests WHERE idempotency_key = ?",
                (request_key,),
            ).fetchone()
            if prior is not None:
                if prior[0] == body_sha256:
                    self._conn.execute("ROLLBACK")
                    return AcceptResult(outcome="duplicate", run_id=prior[1])
                raise Conflict(f"idempotency key {request_key!r} reused with a different body")
            change = self._conn.execute(
                "SELECT state, bench_id FROM changes WHERE change_id = ?", (change_id,)
            ).fetchone()
            if change is None:
                raise ValueError(f"change {change_id!r} not found")
            state, bench_id = str(change[0]), str(change[1])
            if state not in ("failed", "unknown"):
                raise ValueError(f"change {change_id!r} is {state}, not terminal")
            already = self._conn.execute(
                "SELECT 1 FROM change_reconciliations WHERE change_id = ?", (change_id,)
            ).fetchone()
            if already is not None:
                raise Conflict(f"change {change_id!r} is already reconciled")
            if expected_generation is not None:
                current = self.current_generation(bench_id)
                if expected_generation != current:
                    # Stale approval: the bench advanced since the approval
                    # was minted, so the evidence no longer attests this state.
                    raise Conflict(
                        f"bench {bench_id!r} is at generation {current},"
                        f" not {expected_generation}"
                    )
            self._conn.execute(
                "INSERT INTO requests (idempotency_key, body_sha256, run_id, accepted_at)"
                " VALUES (?, ?, ?, ?)",
                (request_key, body_sha256, change_id, now),
            )
            self._conn.execute(
                "INSERT INTO change_reconciliations (change_id, request_key, body_sha256,"
                " reason, evidence_ref_json, reconciled_by, approver_principal, reconciled_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    change_id,
                    request_key,
                    body_sha256,
                    reason,
                    evidence_ref_json,
                    reconciled_by,
                    approver_principal,
                    now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            # A concurrent writer won a uniqueness race; the request writes
            # no release, so the caller's replay/conflict answer is honest.
            raise Conflict(f"reconciliation for change {change_id!r} conflicted: {exc}") from exc
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        return AcceptResult(outcome="accepted", run_id=change_id)

    def reserve_control(
        self,
        bench_id: str,
        token: str,
        kind: str,
        change_id: str | None,
        now: str,
    ) -> None:
        """Record one control in flight on a bench, before its effectful step.

        This is durable recovery evidence, NOT a winner-deciding lock: two
        concurrent appliers both record and still race at the generation
        compare-and-swap (the proven concurrency contract), and a second
        start is arbitrated by the busy-run oracle. ``change_id`` names the
        change an apply is about to mutate so a crash is recovered as
        ``unknown``; it is ``None`` for a run start. The insert is one
        transaction, so the row is durable before any external effect."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "INSERT INTO bench_control_reservations"
                " (token, bench_id, kind, change_id, recorded_at) VALUES (?, ?, ?, ?, ?)",
                (token, bench_id, kind, change_id, now),
            )
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def release_control(self, token: str) -> bool:
        """Clear an in-flight record by its token; False when it is already gone."""
        cursor = self._conn.execute(
            "DELETE FROM bench_control_reservations WHERE token = ?", (token,)
        )
        return cursor.rowcount == 1

    def get_control_reservation(self, bench_id: str) -> dict[str, Any] | None:
        """One in-flight record on a bench (the oldest), or None."""
        row = self._conn.execute(
            "SELECT token, bench_id, kind, change_id, recorded_at"
            " FROM bench_control_reservations WHERE bench_id = ?"
            " ORDER BY recorded_at, token LIMIT 1",
            (bench_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "token": row[0],
            "bench_id": row[1],
            "kind": row[2],
            "change_id": row[3],
            "recorded_at": row[4],
        }

    def recover_abandoned_controls(self, now: str) -> list[str]:
        """Recover controls a dead process left in flight (startup only).

        A record that survives a restart names work that never reached a
        terminal outcome. A change it names that is still ``proposed`` is
        recovered to ``unknown`` — the undecided-outcome evidence the
        contract requires, written state-conditional so an already-terminal
        row is never rewritten — and every record then clears, all in one
        transaction so no bench is half-recovered. A run-start record names
        no change and only clears (the run row and dangling-request sweep
        carry the run's own recovery). Returns the recovered change ids."""
        self._conn.execute("BEGIN IMMEDIATE")
        recovered: list[str] = []
        try:
            rows = self._conn.execute("SELECT change_id FROM bench_control_reservations").fetchall()
            for (change_id,) in rows:
                if change_id is None:
                    continue
                change = self.get_change(str(change_id))
                if change is not None and change["state"] == "proposed":
                    self.set_change_state(
                        str(change_id),
                        "unknown",
                        ["abandoned in-flight control recovered as unknown after restart"],
                        now,
                        only_if_state="proposed",
                    )
                    recovered.append(str(change_id))
            self._conn.execute("DELETE FROM bench_control_reservations")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        return recovered

    # --- fault-injection window (test support) --------------------------------------

    def begin_kill_window(self) -> None:
        """Open BEGIN IMMEDIATE, write a marker run and lease, and return
        with the transaction still OPEN — the sanctioned
        kill-a-process-mid-write window the fault suite aims at: a process
        killed here must leave no trace after recovery. Test support only."""
        self._conn.execute("BEGIN IMMEDIATE")
        self._conn.execute(
            "INSERT INTO runs (run_id, binding_json, principal_id, started_at)"
            " VALUES ('kill-window-run', '{}', 'fault-injector', '1970-01-01T00:00:00Z')"
        )
        self._conn.execute(
            "INSERT INTO leases (bench_id, sequence, lease_id, holder, expires_at, state)"
            " VALUES ('kill-bench', 1, 'kill-lease', 'fault-injector',"
            " '1970-01-01T00:00:00Z', 'active')"
        )

    def commit_kill_window(self) -> None:
        """The committed twin of ``begin_kill_window``: same writes, COMMIT
        issued — the survivor the fault suite's recovery assertions compare
        against."""
        self.begin_kill_window()
        self._conn.execute("COMMIT")
