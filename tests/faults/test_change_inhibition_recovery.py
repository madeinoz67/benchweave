# author: Stephen Eaton
"""Issue #696 wave 2: the per-bench control in-flight record and restart recovery.

A run start and an administrative apply record their in-flight work before
the effectful step (ADR 0395 Accepted amendment, Reservation). The record is
durable recovery evidence, not a lock; the generation CAS and busy-run oracle
arbitrate concurrency. A process killed mid-effect leaves the row, and
startup recovery turns the change it names into ``unknown`` before any
admission. These tests pin the store contract the operations seam rides.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchweave.state.store import Conflict, Store

NOW = "2026-11-30T00:00:00Z"
LATER = "2026-11-30T00:05:00Z"
BENCH = "bench-r"
TARGET = {"id": "pkg-r", "version": "1", "sha256": "a" * 64}


def _seed_proposed(store: Store, change_id: str, *, state: str = "proposed") -> None:
    store.put_change(change_id, BENCH, "package_admission", json.dumps(TARGET), 1, "fixture", NOW)
    if state != "proposed":
        store.set_change_state(change_id, state, ["fixture terminal"], NOW)


def test_v10_control_reservation_table_lands_on_fresh_store(tmp_path: Path) -> None:
    from benchweave.state.migrations import MIGRATIONS

    store = Store.open(tmp_path / "fresh.db")
    try:
        assert store.schema_version() == 10 == MIGRATIONS[-1].version
        columns = [
            str(row[1])
            for row in store.connection.execute("PRAGMA table_info(bench_control_reservations)")
        ]
        assert columns == ["token", "bench_id", "kind", "change_id", "recorded_at"]
    finally:
        store.close()


def test_in_flight_records_are_per_token_and_release_is_by_token(tmp_path: Path) -> None:
    store = Store.open(tmp_path / "reserve.db")
    try:
        # Records are not exclusive: the CAS, not this table, arbitrates races.
        store.reserve_control(BENCH, "tok-1", "change_apply", "chg-1", NOW)
        store.reserve_control(BENCH, "tok-2", "change_apply", "chg-2", LATER)
        held = store.get_control_reservation(BENCH)
        assert held is not None and held["token"] == "tok-1"  # oldest first
        assert store.release_control("tok-1") is True
        assert store.release_control("tok-1") is False  # idempotent release
        remaining = store.get_control_reservation(BENCH)
        assert remaining is not None and remaining["token"] == "tok-2"
    finally:
        store.close()


def test_restart_recovers_the_named_proposed_change_as_unknown(tmp_path: Path) -> None:
    """An in-flight record persisted before effectful work, abandoned by a
    process death, is recovered as ``unknown`` before the next admission."""
    path = tmp_path / "crash.db"
    store = Store.open(path)
    try:
        _seed_proposed(store, "chg-crash")
        store.reserve_control(BENCH, "tok-crash", "change_apply", "chg-crash", NOW)
    finally:
        store.close()

    reopened = Store.open(path)
    try:
        assert reopened.get_control_reservation(BENCH) is not None  # survived the crash
        recovered = reopened.recover_abandoned_controls(LATER)
        assert recovered == ["chg-crash"]
        change = reopened.get_change("chg-crash")
        assert change is not None
        assert change["state"] == "unknown"
        assert "abandoned" in change["reasons"][0]
        assert reopened.get_control_reservation(BENCH) is None
    finally:
        reopened.close()


def test_recovery_clears_change_less_records_and_spares_terminal_changes(
    tmp_path: Path,
) -> None:
    store = Store.open(tmp_path / "recover.db")
    try:
        store.reserve_control("bench-a", "tok-run", "run_start", None, NOW)  # no change
        _seed_proposed(store, "chg-done", state="applied")
        store.reserve_control("bench-b", "tok-done", "change_apply", "chg-done", NOW)
        recovered = store.recover_abandoned_controls(LATER)
        assert recovered == []
        done = store.get_change("chg-done")
        assert done is not None and done["state"] == "applied"  # not rewritten
        assert store.get_control_reservation("bench-a") is None
        assert store.get_control_reservation("bench-b") is None
    finally:
        store.close()


def test_get_change_reconciliation_is_none_until_a_row_exists(tmp_path: Path) -> None:
    store = Store.open(tmp_path / "recon.db")
    try:
        _seed_proposed(store, "chg-failed", state="failed")
        assert store.get_change_reconciliation("chg-failed") is None
        store.connection.execute(
            "INSERT INTO change_reconciliations (change_id, request_key, body_sha256,"
            " reason, evidence_ref_json, reconciled_by, approver_principal, reconciled_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("chg-failed", "rk-1", "b" * 64, "verified", "{}", "ops", "approver", NOW),
        )
        row = store.get_change_reconciliation("chg-failed")
        assert row is not None and row["reason"] == "verified"
    finally:
        store.close()


def test_reconcile_change_kill_between_inserts_leaves_no_partial(tmp_path: Path) -> None:
    """Issue #696 wave 3: the idempotency key and the reconciliation row
    commit together. A failure between the two inserts (here the row's
    ``request_key`` UNIQUE collides with a key filed under another change)
    must roll back BOTH: a key with no row would make a same-body retry
    resolve a request whose change never released, a permanent wedge."""
    store = Store.open(tmp_path / "partial.db")
    try:
        _seed_proposed(store, "chg-target", state="failed")
        _seed_proposed(store, "chg-other", state="failed")
        # File the key under a different change so the FIRST insert (requests)
        # succeeds and the SECOND (change_reconciliations) violates UNIQUE.
        store.connection.execute(
            "INSERT INTO change_reconciliations (change_id, request_key, body_sha256,"
            " reason, evidence_ref_json, reconciled_by, approver_principal, reconciled_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("chg-other", "rk-collide", "b" * 64, "r", "{}", "ops", "approver", NOW),
        )
        with pytest.raises(Conflict):
            store.reconcile_change(
                "chg-target", "rk-collide", "c" * 64, "r", "{}", "ops", "approver", NOW
            )
        assert store.find_request("rk-collide") is None  # the key rolled back
        assert store.get_change_reconciliation("chg-target") is None  # no row
        change = store.get_change("chg-target")
        assert change is not None and change["state"] == "failed"  # original intact
    finally:
        store.close()
