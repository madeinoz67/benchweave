"""WP07 Task 2: v2 migration, generation authority, projections, request lookup."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from benchweave.state.store import Conflict, LeaseNotActive, Store


@pytest.fixture()
def store(tmp_path: Path) -> Iterator[Store]:
    s = Store.open(tmp_path / "state.db")
    yield s
    s.close()


def test_migration_applies_and_reports_version_2(store: Store) -> None:
    assert store.schema_version() >= 2


def test_generation_starts_at_zero_and_bumps_monotonically(store: Store) -> None:
    assert store.current_generation("bench-1") == 0
    first = store.bump_generation("bench-1", "2026-09-12T00:00:00Z")
    second = store.bump_generation("bench-1", "2026-09-12T00:01:00Z")
    assert (first, second) == (1, 2)
    assert store.current_generation("bench-1") == 2


def test_bench_roundtrip_and_listing(store: Store) -> None:
    store.put_bench("bench-1", 1, "observation", "{}", "Apache-2.0", "2026-09-12T00:00:00Z")
    bench = store.get_bench("bench-1")
    assert bench is not None and bench["qualification"] == "observation"
    items, has_more = store.list_benches(limit=10, offset=0)
    assert [b["bench_id"] for b in items] == ["bench-1"] and not has_more


def test_run_state_upsert_increments_revision(store: Store) -> None:
    store.put_run_state("run-1", "bench-1", "accepted", "2026-09-12T00:00:00Z")
    store.put_run_state("run-1", "bench-1", "running", "2026-09-12T00:00:01Z")
    state = store.get_run_state("run-1")
    assert state is not None
    assert state["state"] == "running" and state["revision"] == 2


def test_change_records_and_state_machine(store: Store) -> None:
    store.put_change(
        "chg-1", "bench-1", "trip_reset", "{}", 3, "operator reset", "2026-09-12T00:00:00Z"
    )
    store.set_change_state("chg-1", "applied", [], "2026-09-12T00:00:05Z")
    change = store.get_change("chg-1")
    assert change is not None and change["state"] == "applied"


def test_guarded_change_state_write_refuses_a_terminal_record(store: Store) -> None:
    """The G4 foldref CAS primitive: with ``only_if_state`` the write is
    state-conditional — it lands over the named state and answers
    ``False`` over any other, so a terminal record is unwritable past its
    terminal state by construction (not by a read-then-write check the
    caller could race). The unguarded form still names an unknown id."""
    store.put_change("chg-cas", "bench-1", "trip_reset", "{}", 1, "fixture", "2026-09-12T00:00:00Z")
    assert store.set_change_state(
        "chg-cas", "unknown", ["crash"], "2026-09-12T00:00:01Z", only_if_state="proposed"
    )
    refused = store.set_change_state(
        "chg-cas", "failed", ["later"], "2026-09-12T00:00:02Z", only_if_state="proposed"
    )
    assert refused is False
    change = store.get_change("chg-cas")
    assert change is not None
    assert change["state"] == "unknown" and change["reasons"] == ["crash"]
    with pytest.raises(ValueError, match="not found"):
        store.set_change_state("chg-nope", "failed", [], "2026-09-12T00:00:03Z")


def test_expected_generation_bump_is_a_compare_and_swap(store: Store) -> None:
    """The bump half of the foldref CAS: ``expected_generation`` writes
    only when the bench sits at that generation (``None``, nothing
    written, otherwise) — the two-writer window the upfront fence cannot
    close. The default form is unchanged for every other caller."""
    assert store.bump_generation("bench-1", "2026-09-12T00:00:00Z") == 1
    assert store.bump_generation("bench-1", "2026-09-12T00:00:01Z", expected_generation=1) == 2
    assert store.bump_generation("bench-1", "2026-09-12T00:00:02Z", expected_generation=1) is None
    assert store.current_generation("bench-1") == 2  # the refused bump wrote nothing
    assert store.bump_generation("bench-1", "2026-09-12T00:00:03Z") == 3  # default form


def test_find_request_returns_accepted_row(store: Store) -> None:
    store.accept_request("key-1", "aa" * 32, "run-9", "2026-09-12T00:00:00Z")
    row = store.find_request("key-1")
    assert row is not None and row["run_id"] == "run-9"
    assert store.find_request("missing") is None


def test_lease_not_active_is_typed(store: Store) -> None:
    store.next_lease("bench-x", "lease-1", "run:r1", "2026-09-12T00:01:00Z")
    with pytest.raises(LeaseNotActive):
        store.release_lease("bench-x", 99, "2026-09-12T00:02:00Z")


def test_device_roundtrip_returns_all_fields(store: Store) -> None:
    store.put_device(
        "dev-1",
        "bench-1",
        4,
        '["profile-a"]',
        '{"model": "dmm-1"}',
        "activated",
        "MIT",
        "2026-09-12T00:00:00Z",
    )
    device = store.get_device("dev-1")
    assert device is not None
    assert device == {
        "device_id": "dev-1",
        "bench_id": "bench-1",
        "generation": 4,
        "profiles_json": '["profile-a"]',
        "descriptor_json": '{"model": "dmm-1"}',
        "identity_state": "activated",
        "licence": "MIT",
        "updated_at": "2026-09-12T00:00:00Z",
        # v8's additive column (issue #219, D11): NULL for a device that
        # loaded behind no acknowledgement.
        "acknowledgement_json": None,
    }


def test_list_devices_pages_beyond_limit_and_completes(store: Store) -> None:
    for index in range(3):
        store.put_device(
            f"dev-{index}",
            "bench-1",
            1,
            "[]",
            "{}",
            "activated",
            "MIT",
            "2026-09-12T00:00:00Z",
        )
    first_page, has_more = store.list_devices("bench-1", limit=2, offset=0)
    assert [d["device_id"] for d in first_page] == ["dev-0", "dev-1"] and has_more
    second_page, has_more = store.list_devices("bench-1", limit=2, offset=2)
    assert [d["device_id"] for d in second_page] == ["dev-2"] and not has_more


def test_getters_return_none_for_unknown_ids(store: Store) -> None:
    assert store.get_device("nope") is None
    assert store.get_bench("nope") is None
    assert store.get_run_state("nope") is None


def test_list_benches_has_more_beyond_limit(store: Store) -> None:
    for index in range(3):
        store.put_bench(
            f"bench-{index}", 1, "observation", "{}", "Apache-2.0", "2026-09-12T00:00:00Z"
        )
    items, has_more = store.list_benches(limit=2, offset=0)
    assert [b["bench_id"] for b in items] == ["bench-0", "bench-1"] and has_more
    rest, rest_has_more = store.list_benches(limit=2, offset=2)
    assert [b["bench_id"] for b in rest] == ["bench-2"] and not rest_has_more


# --- #696 wave 1: per-bench change enumeration ------------------------------


def _seed_changes(store: Store) -> None:
    """Two benches, four states, and a (created_at, change_id) tie:
    ``chg-b`` and ``chg-c`` share a timestamp so the change-id half of the
    order is exercised, not just insertion order."""
    store.put_change("chg-a", "bench-1", "trip_reset", "{}", 1, "r", "2026-09-12T00:00:02Z")
    store.put_change("chg-b", "bench-1", "trip_reset", "{}", 1, "r", "2026-09-12T00:00:01Z")
    store.put_change("chg-c", "bench-1", "trip_reset", "{}", 1, "r", "2026-09-12T00:00:01Z")
    store.put_change("chg-d", "bench-1", "trip_reset", "{}", 1, "r", "2026-09-12T00:00:03Z")
    store.put_change("chg-e", "bench-2", "trip_reset", "{}", 1, "r", "2026-09-12T00:00:00Z")
    store.set_change_state("chg-b", "failed", ["trip"], "2026-09-12T00:00:04Z")
    store.set_change_state("chg-c", "unknown", ["crash"], "2026-09-12T00:00:04Z")
    store.set_change_state("chg-d", "applied", [], "2026-09-12T00:00:04Z")
    store.set_change_state("chg-e", "failed", ["trip"], "2026-09-12T00:00:04Z")


def test_list_changes_orders_by_created_at_then_change_id(store: Store) -> None:
    _seed_changes(store)
    ids = [c["change_id"] for c in store.list_changes("bench-1")]
    assert ids == ["chg-b", "chg-c", "chg-a", "chg-d"]


def test_list_changes_filters_by_state(store: Store) -> None:
    _seed_changes(store)
    unresolved = store.list_changes("bench-1", states=("failed", "unknown"))
    assert [c["change_id"] for c in unresolved] == ["chg-b", "chg-c"]
    only_failed = store.list_changes("bench-1", states=("failed",))
    assert [c["change_id"] for c in only_failed] == ["chg-b"]


def test_list_changes_empty_states_tuple_is_empty_and_unknown_bench_is_empty(
    store: Store,
) -> None:
    _seed_changes(store)
    assert store.list_changes("bench-1", states=()) == []
    assert store.list_changes("bench-absent") == []


def test_list_changes_returns_decoded_records_for_one_bench_only(store: Store) -> None:
    _seed_changes(store)
    records = store.list_changes("bench-1", states=("failed",))
    assert len(records) == 1
    record = records[0]
    assert record["change_id"] == "chg-b"
    assert record["bench_id"] == "bench-1"
    assert record["state"] == "failed"
    assert record["reasons"] == ["trip"]
    assert store.list_changes("bench-2")[0]["change_id"] == "chg-e"


def test_list_changes_survives_restart(store: Store, tmp_path: Path) -> None:
    _seed_changes(store)
    before = store.list_changes("bench-1", states=("failed", "unknown"))
    store.close()
    reopened = Store.open(tmp_path / "state.db")
    try:
        after = reopened.list_changes("bench-1", states=("failed", "unknown"))
    finally:
        reopened.close()
    assert [c["change_id"] for c in after] == [c["change_id"] for c in before]
    assert [c["state"] for c in after] == ["failed", "unknown"]


# --- #696 wave 3: atomic append-only reconciliation writer ------------------

NOW = "2026-09-12T00:00:02Z"
_EVIDENCE_JSON = '{"id": "ev-1", "version": "1", "sha256": "' + "a" * 64 + '"}'


def _failed_change(store: Store, change_id: str = "chg-f", bench_id: str = "bench-1") -> str:
    store.put_change(change_id, bench_id, "trip_reset", "{}", 1, "r", "2026-09-12T00:00:00Z")
    store.set_change_state(change_id, "failed", ["apply failed"], "2026-09-12T00:00:01Z")
    return change_id


def _reconcile(
    store: Store,
    change_id: str,
    key: str = "rk-1",
    body: str = "b" * 64,
    *,
    expected_generation: int | None = None,
) -> object:
    return store.reconcile_change(
        change_id,
        key,
        body,
        "verified state",
        _EVIDENCE_JSON,
        "ops-1",
        "approver-1",
        NOW,
        expected_generation=expected_generation,
    )


def test_reconcile_change_writes_the_row_and_files_the_key(store: Store) -> None:
    change_id = _failed_change(store)
    before = store.get_change(change_id)
    result = _reconcile(store, change_id)
    assert result.outcome == "accepted" and result.run_id == change_id  # type: ignore[attr-defined]
    row = store.get_change_reconciliation(change_id)
    assert row is not None
    assert row["request_key"] == "rk-1" and row["body_sha256"] == "b" * 64
    assert store.find_change_reconciliation("rk-1") == row
    # The idempotency key is filed in the same transaction, under the change id.
    filed = store.find_request("rk-1")
    assert filed is not None and filed["run_id"] == change_id
    # The original terminal evidence is untouched (the row is append-only).
    after = store.get_change(change_id)
    assert after is not None and before is not None
    assert after["state"] == "failed" and after["reasons"] == ["apply failed"]
    assert after["updated_at"] == before["updated_at"]


def test_reconcile_change_identical_replay_is_one_row_and_duplicate(store: Store) -> None:
    change_id = _failed_change(store)
    first = _reconcile(store, change_id)
    replay = _reconcile(store, change_id, body="b" * 64)
    assert first.outcome == "accepted" and replay.outcome == "duplicate"  # type: ignore[attr-defined]
    assert replay.run_id == change_id  # type: ignore[attr-defined]
    count = store.connection.execute("SELECT COUNT(*) FROM change_reconciliations").fetchone()[0]
    assert count == 1


def test_reconcile_change_key_reuse_with_a_different_body_conflicts(store: Store) -> None:
    change_id = _failed_change(store)
    _reconcile(store, change_id, body="b" * 64)
    with pytest.raises(Conflict):
        _reconcile(store, change_id, body="c" * 64)
    count = store.connection.execute("SELECT COUNT(*) FROM change_reconciliations").fetchone()[0]
    assert count == 1


def test_reconcile_change_already_reconciled_under_a_new_key_conflicts(store: Store) -> None:
    change_id = _failed_change(store)
    _reconcile(store, change_id, key="rk-1")
    with pytest.raises(Conflict):
        _reconcile(store, change_id, key="rk-2", body="c" * 64)


def test_reconcile_change_refuses_unknown_and_nonterminal(store: Store) -> None:
    with pytest.raises(ValueError):
        _reconcile(store, "chg-nope")
    store.put_change("chg-p", "bench-1", "trip_reset", "{}", 1, "r", NOW)  # proposed
    with pytest.raises(ValueError):
        _reconcile(store, "chg-p", key="rk-p")
    store.put_change("chg-a", "bench-1", "trip_reset", "{}", 1, "r", NOW)
    store.set_change_state("chg-a", "applied", [], NOW)
    with pytest.raises(ValueError):
        _reconcile(store, "chg-a", key="rk-a")


def test_reconcile_change_generation_mismatch_writes_nothing(store: Store) -> None:
    """A stale approval (bench moved since it was approved) writes no release
    and no idempotency key: the generation is re-checked inside the writer's
    transaction, so a mismatch rolls the whole request back."""
    change_id = _failed_change(store)
    assert store.bump_generation("bench-1", NOW) == 1
    with pytest.raises(Conflict):
        _reconcile(store, change_id, expected_generation=2)  # current generation is 1
    assert store.get_change_reconciliation(change_id) is None
    assert store.find_request("rk-1") is None
    change = store.get_change(change_id)
    assert change is not None and change["state"] == "failed"
