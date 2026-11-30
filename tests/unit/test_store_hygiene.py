"""D13 batch A: the store-side hygiene register, pinned per named item.

``docs/compatibility.md`` row D13 groups the known seam/transport
residuals. Its STORE-side named items are enumerated here, each pinned by
its own assert (this file is the register of record for the batch):

1. lease expiry — "an expired-unreleased lease keeps its bench ``busy``":
   the seam's active-lease reads (the bench projection's ``busy`` flag)
   must treat an ACTIVE row whose stored ``expires_at`` has passed as no
   lease. The stored stamp is the oracle (``limits.max_lease_ms`` is the
   mint-time ceiling, not the read-time authority) and the seam's injected
   clock decides "now", exactly the Task-3 takeover idiom.
2. events cursor-read index — the ``events`` table's cursor-read path is
   served by a named, migration-tracked index, proven by EXPLAIN QUERY
   PLAN (an index that exists but is not used fails this pin).
3. crash-window — ``accept_request``→``create_run`` is two transactions;
   a process death between them wedges the §9 request key. The startup
   recovery path (the app lifespan's ONE recovery entrypoint) reconciles
   the dangling key so the same ``request_id`` proceeds. Batch B added
   the ``lease_renew`` §9 keys (whose ``run_id`` column holds a LEASE id),
   so the sweep's anti-join now also resolves in ``leases``.
4. lease-close hygiene — ``release_lease`` and ``consume_lease`` are one
   guarded active→released transition (shared private helper), pinned as
   behaviorally identical.

Transport-side D13 items (MCP body ceiling, ``internal_error`` text /
``correlation_id``, ``change_apply`` retry semantics, the async
single-loop posture) are NOT store hygiene and stay in their WP08 batch.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import test_seam_control as control_module
from test_seam_control import (
    BENCH_ID,
    LIMITS,
    NOW,
    SeamControl,
    _control,
)
from test_seam_control import (
    seam_control as _seam_control_fixture,
)

from benchweave.control.coordinator import _iso_plus_ms
from benchweave.interfaces import errors
from benchweave.interfaces.app import _recover_interrupted_runs
from benchweave.interfaces.identity import Identity
from benchweave.interfaces.operations import scoped_request_key
from benchweave.state.migrations import MIGRATIONS
from benchweave.state.store import LeaseNotActive, Store

# pytest registers module-level fixture objects by attribute name, so the
# alias assignment is what makes the sibling module's full seam bootstrap
# resolvable for this suite's ``seam_control`` parameters (the tests/unit
# answer to tests/integration/conftest.py's re-export — a second conftest
# would collide with it as a duplicate module under mypy).
seam_control = _seam_control_fixture

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures" / "execution"

# The windowed cursor read, verbatim from Store.read_events_after's paging
# branch — the query the events index must serve.
_CURSOR_READ_SQL = (
    "SELECT event_json FROM events WHERE stream_id = ? AND sequence > ? ORDER BY sequence LIMIT ?"
)


# --- D13 item 1: lease expiry un-pins the bench ----------------------------------


def test_d13_expired_unreleased_lease_stops_pinning_bench_busy(
    seam_control: SeamControl, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored ``expires_at`` (minted under the ``max_lease_ms``
    ceiling) is the read-time oracle: before it the bench reads busy, at
    and after it the lease pins nothing — and the bench admits a fresh run
    and a fresh lease. The clock is the seam's injected one, advanced by
    rebinding the fixture module's frozen NOW (the same injection point
    Task 3's expiry tests used)."""
    ops = seam_control.ops
    ceiling = int(LIMITS["max_lease_ms"])
    frozen = control_module.NOW
    lease = ops.lease_create(_control("p1"), BENCH_ID, "lease-exp-busy-1", 1, ceiling)
    assert str(lease["expires_at"]) == _iso_plus_ms(NOW, ceiling)

    # Mirror: before the stored expiry the bench is busy.
    assert ops.bench_get(_control("p1"), BENCH_ID)["busy"] is True
    monkeypatch.setattr(control_module, "NOW", _iso_plus_ms(frozen, ceiling - 1000))
    assert ops.bench_get(_control("p1"), BENCH_ID)["busy"] is True

    # At the expiry instant the lease is gone (now >= expires_at)…
    monkeypatch.setattr(control_module, "NOW", _iso_plus_ms(frozen, ceiling))
    assert ops.bench_get(_control("p1"), BENCH_ID)["busy"] is False
    # …and every instant after.
    monkeypatch.setattr(control_module, "NOW", _iso_plus_ms(frozen, ceiling + 1000))
    assert ops.bench_get(_control("p1"), BENCH_ID)["busy"] is False

    # Admissibility: a fresh run and a fresh lease are both accepted on a
    # bench whose only lease expired unreleased.
    run = ops.run_start(
        _control("p1"),
        BENCH_ID,
        str(seam_control.binding_ref["id"]),
        seam_control.binding_ref,
        1,
        None,
    )
    assert run["state"] in ("accepted", "running")
    seam_control.release.set()
    seam_control.worker.join(timeout=10)
    fresh = ops.lease_create(_control("p2"), BENCH_ID, "lease-after-expiry", 1, 1000)
    assert fresh["state"] == "active"


def test_d13_live_lease_helper_fails_open_on_unparseable_stamp(
    seam_control: SeamControl,
) -> None:
    """A corrupt ``expires_at`` cannot wedge the bench: the lease-state
    row is still ACTIVE, but no parseable deadline exists, so the busy
    read treats it as no lease (the takeover path already fails the same
    row closed ``not_found`` — Task 3's truthful branch)."""
    seam_control.store.next_lease(
        BENCH_ID, "lease-corrupt-1", holder="p1", expires_at="not-a-timestamp"
    )
    lease = seam_control.ops._live_lease(BENCH_ID)
    assert lease is None
    assert seam_control.ops.bench_get(_control("p1"), BENCH_ID)["busy"] is False


# --- D13 item 2: events cursor-read index -----------------------------------------


def test_d13_events_cursor_read_is_served_by_the_migration_index(
    tmp_path: Path,
) -> None:
    """The falsifier is the plan itself: the cursor-read query must SEARCH
    via the v4 index (``idx_events_stream_seq``), never SCAN the table —
    an index that exists but is not used fails this pin."""
    store = Store.open(tmp_path / "hygiene.db")
    try:
        assert store.schema_version() == MIGRATIONS[-1].version == 10
        plans = store.connection.execute(
            "EXPLAIN QUERY PLAN " + _CURSOR_READ_SQL, ("bench.sim-bench", 0, 100)
        ).fetchall()
        detail = " | ".join(str(row[3]) for row in plans)
        assert "USING INDEX idx_events_stream_seq" in detail, detail
        assert "SCAN events" not in detail, detail
    finally:
        store.close()


def test_d13_store_stays_clock_free_expiry_lives_at_the_seam() -> None:
    """The store's constitution is caller-supplied timestamps (no clock
    reads), so expiry enforcement lives in the seam's injected clock, not
    the store — structural pin mirroring the no-device-I/O test."""
    source = (ROOT / "src" / "benchweave" / "state" / "store.py").read_text(encoding="utf-8")
    for banned in ("import time", "from datetime", "time.time", "datetime.now"):
        assert banned not in source, f"state code must stay clock-free: {banned}"


# --- D13 item 3: crash-window reconciliation --------------------------------------


def test_d13_crash_window_request_key_reconciles_and_retry_proceeds(
    seam_control: SeamControl,
) -> None:
    """Split state written directly with sqlite3 (the store's own
    connection): the ``requests`` row a dead process committed between
    ``accept_request`` and ``create_run``, and the ``runs`` row it never
    wrote. Pre-recovery the same-body retry fails honestly (``not_found``
    on the run that never materialized); the lifespan's recovery
    entrypoint reconciles the key; the SAME request id then proceeds."""
    ops = seam_control.ops
    store = seam_control.store
    request_id = str(seam_control.binding_ref["id"])
    key = scoped_request_key("p1", "run_start", request_id)
    body_sha = hashlib.sha256(
        json.dumps(seam_control.binding_ref, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    store.connection.execute(
        "INSERT INTO requests (idempotency_key, body_sha256, run_id, accepted_at)"
        " VALUES (?, ?, ?, ?)",
        (key, body_sha, "run-ghost-1", NOW),
    )

    # The honest wedge: the replay peek resolves the key, the projection
    # cannot resolve the run.
    with pytest.raises(errors.OperationFailure) as exc:
        ops.run_start(_control("p1"), BENCH_ID, request_id, seam_control.binding_ref, 1, None)
    assert exc.value.failure.code == "not_found"

    # The recovery idiom WP03 already uses: the lifespan's one recovery
    # entrypoint (RunCoordinator.recover_interrupted + this task's
    # dangling-key sweep riding the same startup path).
    _recover_interrupted_runs(store, FIXTURES, emit_keep=100, now_iso=lambda: NOW)
    assert store.find_request(key) is None

    run = ops.run_start(_control("p1"), BENCH_ID, request_id, seam_control.binding_ref, 1, None)
    assert run["state"] in ("accepted", "running")


def test_d13_sweep_spares_change_submit_keys(
    seam_control: SeamControl,
) -> None:
    """``change_submit`` files §9 keys whose ``run_id`` column holds a
    change id (there is no run and never will be). The crash-window sweep
    must scope itself to RUN keys: a change key survives with its §9
    replay intact — the same request id replays to the EXISTING change,
    never a fresh filing — while a genuine dangling run key is still
    purged in the same sweep."""
    ops = seam_control.ops
    store = seam_control.store
    admin = Identity("admin-1", "stg", frozenset({"stg:admin"}), 2**31)
    target = {"id": "t", "version": "1", "sha256": "0" * 64}
    first = ops.change_submit(admin, "chg-d13", BENCH_ID, "trip_reset", target, 1, "d13 covering")
    assert first["state"] == "proposed"

    store.reconcile_dangling_requests()  # the restart-class sweep
    key = scoped_request_key("admin-1", "change_submit", "chg-d13")
    assert store.find_request(key) is not None, "change keys are not dangling"
    assert store.get_change(str(first["change_id"])) is not None

    second = ops.change_submit(admin, "chg-d13", BENCH_ID, "trip_reset", target, 1, "d13 covering")
    assert second["change_id"] == first["change_id"]  # replay, not a re-file

    # Mirror in the same sweep pass: a genuine dangling run key still goes.
    run_key = scoped_request_key("p1", "run_start", "req-mirror")
    store.connection.execute(
        "INSERT INTO requests (idempotency_key, body_sha256, run_id, accepted_at)"
        " VALUES (?, ?, ?, ?)",
        (run_key, "0" * 64, "run-ghost-2", NOW),
    )
    assert store.reconcile_dangling_requests() == [run_key]


def test_d13_sweep_spares_lease_renew_keys(seam_control: SeamControl) -> None:
    """``lease_renew`` files §9 keys whose ``run_id`` column holds the LEASE
    id (renewal re-issues the same identity at a new sequence, so a lease
    row has existed since creation — a renewal key is never dangling).
    The sweep's anti-join resolves in ``leases`` too: renewal keys keep
    their §9 replay protection across restarts while a genuine dangling
    run key still purges in the same pass."""
    ops = seam_control.ops
    store = seam_control.store
    ident = _control("p1")
    lease = ops.lease_create(ident, BENCH_ID, "lease-sweep-1", 1, 600_000)
    renewed = ops.lease_renew(
        ident, str(lease["lease_id"]), "lease-sweep-1r", lease["sequence"], 2000
    )

    store.reconcile_dangling_requests()  # the restart-class sweep
    key = scoped_request_key("p1", "lease_renew", "lease-sweep-1r")
    assert store.find_request(key) is not None, "renewal keys are not dangling"
    replay = ops.lease_renew(
        ident, str(lease["lease_id"]), "lease-sweep-1r", lease["sequence"], 2000
    )
    assert replay == renewed  # the same renewal survives the restart-class sweep

    # Mirror in the same pass: a genuine dangling run key still goes.
    run_key = scoped_request_key("p1", "run_start", "req-mirror-lease")
    store.connection.execute(
        "INSERT INTO requests (idempotency_key, body_sha256, run_id, accepted_at)"
        " VALUES (?, ?, ?, ?)",
        (run_key, "0" * 64, "run-ghost-3", NOW),
    )
    assert store.reconcile_dangling_requests() == [run_key]


# --- D13 item 4: the lease-close transition ----------------------------------------


def test_d13_release_and_consume_are_one_guarded_transition(
    tmp_path: Path,
) -> None:
    """``release_lease`` and ``consume_lease`` share one private guarded
    active→released transition (the Task-3 review fold): both stamp the
    close time into ``expires_at``, both refuse anything not active, and
    neither can close the other's row twice."""
    store = Store.open(tmp_path / "hygiene.db")
    try:
        first = store.next_lease("bench-h", "lease-h-1", "p1", "2030-01-01T00:00:00Z")
        store.release_lease("bench-h", first.sequence, "2026-09-12T00:00:09Z")
        rows = store.list_leases("bench-h")
        assert (rows[0].state, rows[0].expires_at) == (
            "released",
            "2026-09-12T00:00:09Z",
        )
        with pytest.raises(LeaseNotActive):
            store.consume_lease("bench-h", first.sequence, "2026-09-12T00:00:10Z")

        second = store.next_lease("bench-h", "lease-h-2", "p1", "2030-01-01T00:00:00Z")
        store.consume_lease("bench-h", second.sequence, "2026-09-12T00:00:11Z")
        rows = store.list_leases("bench-h")
        assert (rows[1].state, rows[1].expires_at) == (
            "released",
            "2026-09-12T00:00:11Z",
        )
        with pytest.raises(LeaseNotActive):
            store.release_lease("bench-h", second.sequence, "2026-09-12T00:00:12Z")

        assert store.get_active_lease("bench-h") is None
    finally:
        store.close()


# --- issue #43 slice 1: v5 capture staging --------------------------------------


# The crash-recovery sweep's serving read, verbatim from the writer's
# reclaim path — the query the v5 state index must serve.
_SWEEP_READ_SQL = "SELECT capture_id FROM capture_staging WHERE state = 'staged'"


def _table_columns(store: Store, table: str) -> list[str]:
    rows = store.connection.execute(f"PRAGMA table_info({table})").fetchall()
    return [str(row[1]) for row in rows]


def _apply_subset(tmp_path: Path, versions: int) -> None:
    """Hand-apply the first ``versions`` migrations the way the store does,
    so a database can be created AT an older schema version for upgrade
    arms (the migration list itself stays global and untouched)."""
    import sqlite3

    connection = sqlite3.connect(str(tmp_path / "upgrade.db"), isolation_level=None)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=FULL")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    for migration in MIGRATIONS[:versions]:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in migration.statements:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_migrations (version, applied_at)"
                " VALUES (?, 'applied-by-migration')",
                (migration.version,),
            )
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")
    connection.close()


def test_v5_capture_staging_tables_and_the_sweep_serving_index(
    tmp_path: Path,
) -> None:
    """Fresh database: v5 lands (a fresh store now tops out at v6, the
    issue #194 disposition tables), both
    staging tables exist with the designed columns — nullable
    ``artifact_id``/``started_at`` so the capture→artifact linkage survives
    chunk deletion — and the sweep's state read is served by the named,
    migration-tracked index (an index that exists but is not used fails
    this pin, exactly like the v4 events pin)."""
    store = Store.open(tmp_path / "v5.db")
    try:
        assert store.schema_version() == 10
        assert _table_columns(store, "capture_staging") == [
            "capture_id",
            "context_key",
            "state",
            "reserved_bytes",
            "charged_bytes",
            "format",
            "sample_count",
            "artifact_id",
            "started_at",
            "created_at",
            "updated_at",
        ]
        assert _table_columns(store, "capture_chunks") == [
            "capture_id",
            "seq",
            "data",
            "byte_length",
        ]
        plans = store.connection.execute("EXPLAIN QUERY PLAN " + _SWEEP_READ_SQL).fetchall()
        detail = " | ".join(str(row[3]) for row in plans)
        assert "USING INDEX idx_capture_staging_state" in detail, detail
        assert "SCAN capture_staging" not in detail, detail
    finally:
        store.close()


def test_v5_upgrade_from_a_v4_database(tmp_path: Path) -> None:
    """A database left at v4 by an older gateway upgrades in place: opening
    applies the pending v5 and v6 (one empty-table transaction each) and
    lands at 6."""
    _apply_subset(tmp_path, 4)
    store = Store.open(tmp_path / "upgrade.db")
    try:
        assert store.schema_version() == 10
        assert _table_columns(store, "capture_staging"), "v5 tables must exist"
    finally:
        store.close()


def test_refuse_newer_schema_is_loud(tmp_path: Path) -> None:
    """B6: a database written by a NEWER gateway (on-disk MAX(version)
    above the newest known migration) is refused loudly at open — the
    family has paid for silent downgrade twice; v5 makes downgrade
    reachable for the first time (the fixture's future version rides one
    above the chain's current top)."""
    import sqlite3

    path = tmp_path / "newer.db"
    connection = sqlite3.connect(str(path), isolation_level=None)
    connection.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    connection.execute(
        "INSERT INTO schema_migrations (version, applied_at) VALUES (?, 'future')",
        (MIGRATIONS[-1].version + 1,),
    )
    connection.close()
    with pytest.raises(RuntimeError, match="refuse_newer_schema"):
        Store.open(path)


def test_a_failing_migration_rolls_back_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sabotage guard (external-review arm): a crafted migration whose
    SECOND statement fails must leave zero partial tables behind — the
    whole migration rolls back and the schema stays at the last good
    version. Pins the per-migration BEGIN IMMEDIATE / ROLLBACK discipline
    against regression."""
    from benchweave.state import store as store_module
    from benchweave.state.migrations import Migration

    sabotaged = MIGRATIONS + (
        Migration(
            version=99,
            statements=(
                "CREATE TABLE sabotage_probe (id INTEGER)",
                "INSERT INTO no_such_table VALUES (1)",
            ),
        ),
    )
    monkeypatch.setattr(store_module, "MIGRATIONS", sabotaged)
    with pytest.raises(Exception, match="no_such_table"):
        Store.open(tmp_path / "sabotage.db")
    monkeypatch.undo()  # reopen under the REAL migration list
    reopened = Store.open(tmp_path / "sabotage.db")
    try:
        tables = {
            str(row[0])
            for row in reopened.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "sabotage_probe" not in tables, "a failed migration left partial state"
        assert reopened.schema_version() == MIGRATIONS[-1].version
    finally:
        reopened.close()


# --- issue #199: v7 archive-tier columns ------------------------------------------


#: The four v7 columns, in migration order (ALTER TABLE appends land in
#: this order at the table's tail).
_V7_ARCHIVE_COLUMNS = [
    "archived_artifact_id",
    "archived_byte_length",
    "archive_destination",
    "archive_verified_at",
]


def test_v7_archive_columns_land_additive_on_fresh_and_upgrading_stores(
    tmp_path: Path,
) -> None:
    """Issue #199's migration v7: four additive ``ALTER TABLE dispositions
    ADD COLUMN``s (all nullable, zero CHECKs, no new table or index — the
    v5/v6 additive discipline; ADD COLUMN rewrites no data, the widening
    sense v6's index-creation on pre-existing tables already established).
    A v6-shaped INSERT (no archive columns named) still lands — the
    columns default NULL, so v6-era rows and writers are unaffected — and
    a store left at v6 by an older gateway upgrades in place."""
    store = Store.open(tmp_path / "v7.db")
    try:
        assert store.schema_version() == MIGRATIONS[-1].version == 10
        columns = _table_columns(store, "dispositions")
        assert columns[-4:] == _V7_ARCHIVE_COLUMNS
        assert len(columns) == 25, (
            "the 21 v6 columns plus exactly the four archive columns — additive, nothing else moved"
        )
        store.connection.execute(
            "INSERT INTO dispositions (disposition_id, invocation_id,"
            " row_kind, target_id, data_class, matched_scope, matched_rule,"
            " on_disposition, anchor_kind, disposal_date, bytes,"
            " deleted_byte_length, decision_artifact_id, decision_sha256,"
            " executed_at, outcome)"
            " VALUES ('dsp-v7probe', 'dsp-inv-v7probe', 'capture',"
            " 'cap-v7probe', 'capture:waveform_f64le', 'class', 'r1',"
            " 'delete', 'landing', '2026-09-20T00:00:00Z', 1, 0,"
            " 'art-v7probe', '" + "0" * 64 + "', '2026-09-27T00:00:00Z',"
            " 'deleted')"
        )
        row = store.connection.execute(
            "SELECT archived_artifact_id, archived_byte_length,"
            " archive_destination, archive_verified_at FROM dispositions"
            " WHERE disposition_id = 'dsp-v7probe'"
        ).fetchone()
        assert row == (None, None, None, None), (
            "the archive columns must be nullable — a v6-shaped insert "
            "lands with NULL archive fields"
        )
    finally:
        store.close()

    _apply_subset(tmp_path, 6)  # a store left at v6 by an older gateway
    upgraded = Store.open(tmp_path / "upgrade.db")
    try:
        assert upgraded.schema_version() == 10
        assert _table_columns(upgraded, "dispositions")[-4:] == _V7_ARCHIVE_COLUMNS
    finally:
        upgraded.close()


# --- issue #219: v8 device acknowledgement column -------------------------------


def test_v8_device_acknowledgement_column_adds_and_upgrades(tmp_path: Path) -> None:
    """Issue #219's migration v8: one additive ``ALTER TABLE devices ADD
    COLUMN acknowledgement_json TEXT`` — the admission record's persisted
    operator acknowledgement (D11). A v7-shaped device INSERT (no
    acknowledgement named) still lands with the column NULL, and a store
    left at v7 by an older gateway upgrades in place."""
    store = Store.open(tmp_path / "v8.db")
    try:
        assert store.schema_version() == MIGRATIONS[-1].version == 10
        assert _table_columns(store, "devices")[-1] == "acknowledgement_json", (
            "v8 adds exactly the one column, appended last"
        )
        store.connection.execute(
            "INSERT INTO devices (device_id, bench_id, generation, profiles_json,"
            " descriptor_json, identity_state, licence, updated_at)"
            " VALUES ('dev-v8probe', 'bench-v8probe', 1, '[]', '{}', 'matched',"
            " 'proprietary', '2026-09-28T00:00:00Z')"
        )
        row = store.connection.execute(
            "SELECT acknowledgement_json FROM devices WHERE device_id = 'dev-v8probe'"
        ).fetchone()
        assert row == (None,), "the column must be nullable for v7-era writers"
        fetched = store.get_device("dev-v8probe")
        assert fetched is not None and fetched["acknowledgement_json"] is None
    finally:
        store.close()

    _apply_subset(tmp_path, 7)  # a store left at v7 by an older gateway
    upgraded = Store.open(tmp_path / "upgrade.db")
    try:
        assert upgraded.schema_version() == 10
        assert _table_columns(upgraded, "devices")[-1] == "acknowledgement_json"
    finally:
        upgraded.close()


# --- #696 wave 1: v9 change reconciliation table and serving index ----------------

_V9_RECONCILIATION_COLUMNS = [
    "change_id",
    "request_key",
    "body_sha256",
    "reason",
    "evidence_ref_json",
    "reconciled_by",
    "approver_principal",
    "reconciled_at",
]

#: The per-bench enumeration a run/apply gate rides: filter one bench and
#: its unresolved states, in the authoritative (created_at, change_id) order.
_LIST_CHANGES_SQL = (
    "SELECT change_id FROM changes WHERE bench_id = ? AND state IN (?, ?)"
    " ORDER BY created_at, change_id"
)


def test_v9_change_reconciliation_table_and_index_land_on_fresh_and_upgrading_stores(
    tmp_path: Path,
) -> None:
    """Issue #696 wave 1's migration v9: the append-only reconciliation
    relation plus the per-bench serving index. A v8 store upgrades in
    place and keeps its change rows enumerable."""
    import sqlite3

    store = Store.open(tmp_path / "v9.db")
    try:
        assert store.schema_version() == MIGRATIONS[-1].version == 10
        assert _table_columns(store, "change_reconciliations") == _V9_RECONCILIATION_COLUMNS
        indexes = {str(row[1]) for row in store.connection.execute("PRAGMA index_list(changes)")}
        assert "idx_changes_bench_state_created" in indexes
    finally:
        store.close()

    _apply_subset(tmp_path, 8)  # a store left at v8 by an older gateway
    connection = sqlite3.connect(str(tmp_path / "upgrade.db"), isolation_level=None)
    connection.execute(
        "INSERT INTO changes (change_id, bench_id, kind, target_ref_json,"
        " expected_generation, reason, state, reasons_json, created_at, updated_at)"
        " VALUES ('chg-v8', 'bench-v8', 'trip_reset', '{}', 1, 'r', 'failed',"
        " '[\"trip\"]', '2026-09-29T00:00:00Z', '2026-09-29T00:00:00Z')"
    )
    connection.close()
    upgraded = Store.open(tmp_path / "upgrade.db")
    try:
        assert upgraded.schema_version() == 10
        assert _table_columns(upgraded, "change_reconciliations") == _V9_RECONCILIATION_COLUMNS
        assert [c["change_id"] for c in upgraded.list_changes("bench-v8")] == ["chg-v8"]
    finally:
        upgraded.close()


def test_v9_list_changes_is_served_by_the_migration_index(tmp_path: Path) -> None:
    """The falsifier is the plan itself: the per-bench enumeration must use
    ``idx_changes_bench_state_created``, never SCAN the table — an index
    that exists but is not used fails this pin."""
    store = Store.open(tmp_path / "v9-index.db")
    try:
        plans = store.connection.execute(
            "EXPLAIN QUERY PLAN " + _LIST_CHANGES_SQL, ("bench-1", "failed", "unknown")
        ).fetchall()
        detail = " | ".join(str(row[3]) for row in plans)
        assert "idx_changes_bench_state_created" in detail, detail
        assert "SCAN changes" not in detail, detail
    finally:
        store.close()
