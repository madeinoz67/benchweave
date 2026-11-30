# author: Stephen Eaton
"""Issue #696 wave 2: the shared seam-side change-inhibition gate.

A run start or a sibling apply on a bench holding an unresolved (failed or
unknown) administrative change is refused synchronously at the seam, before
a lease is used and before an apply changes the bench, with ``policy_denied``
and the stable ``change_inhibited:`` prefix. Scope is the affected control
when committed metadata proves the overlap; otherwise bench-wide inhibition
is the conservative fallback; an opaque reference and a stale client view
are never read as safety. Each criterion has its own mutation kill.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from benchweave.content.store import ContentStore
from benchweave.interfaces import errors
from benchweave.interfaces.bootstrap import admit_startup_bench
from benchweave.interfaces.identity import Identity, issue
from benchweave.interfaces.operations import Operations
from benchweave.interfaces.validation import SeamValidator
from benchweave.interfaces.worker import RunWorker
from benchweave.state.store import Store
from benchweave.vendoring import active_contract_family

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "execution"
CORPUS = active_contract_family("interface")
BENCH = "sim-bench"  # the bootstrap bench (fixtures/execution/bench.json)
SECRET = b"test-issuer-secret"
NOW = "2026-09-12T00:00:00Z"
LATER = "2026-09-12T00:05:00Z"
LIMITS = {
    "max_json_bytes": 1048576,
    "max_page_size": 1000,
    "max_chunk_bytes": 65536,
    "max_lease_ms": 600000,
    "min_poll_ms": 100,
    "max_admission_ms": 5000,
}
TARGET = {"id": "t", "version": "1", "sha256": "0" * 64}


def _admin(principal: str = "admin-1") -> Identity:
    return Identity(principal, "stg", frozenset({"stg:admin"}), 2**31)


def _control(principal: str = "ctrl-1") -> Identity:
    return Identity(principal, "stg", frozenset({"stg:control"}), 2**31)


class _StubWorker:
    """Records submits; never executes (the admission gate is the subject)."""

    def __init__(self) -> None:
        self.submitted = 0

    def submit(
        self, run_id: str, principal_id: str, binding_ref: dict[str, Any], bench_id: str
    ) -> None:
        del run_id, principal_id, binding_ref, bench_id
        self.submitted += 1


class Gate:
    ops: Operations
    store: Store
    content: ContentStore
    binding_ref: dict[str, Any]
    worker: _StubWorker


@pytest.fixture()
def gate(tmp_path: Path) -> Iterator[Gate]:
    store = Store.open(tmp_path / "state.db")
    content = ContentStore(store)
    admit_startup_bench(store, content, FIXTURES, now=NOW)
    binding_raw = (FIXTURES / "run-binding.json").read_bytes()
    binding_doc = json.loads(binding_raw)
    worker = _StubWorker()
    ops = Operations(
        store,
        content,
        validator=SeamValidator(CORPUS),
        gateway_id="gw-inhibit",
        limits=LIMITS,
        issuer_secret=SECRET,
        worker=cast(RunWorker, worker),
        now_epoch=lambda: 0,
        now_iso=lambda: NOW,
    )
    g = Gate()
    g.ops = ops
    g.store = store
    g.content = content
    g.worker = worker
    g.binding_ref = {
        "id": str(binding_doc["request_id"]),
        "version": str(binding_doc["contract_version"]),
        "sha256": hashlib.sha256(binding_raw).hexdigest(),
    }
    yield g
    store.close()


def _start(
    gate: Gate, *, binding_ref: dict[str, Any] | None = None, lease_id: str | None = None
) -> dict[str, Any]:
    ref = binding_ref or gate.binding_ref
    return gate.ops.run_start(_control(), BENCH, str(ref["id"]), ref, 1, lease_id)


def _failed_change(
    gate: Gate, kind: str = "trip_reset", target: dict[str, Any] | None = None
) -> str:
    change = gate.ops.change_submit(_admin(), f"sub-{kind}", BENCH, kind, target or TARGET, 1, "r")
    change_id = str(change["change_id"])
    gate.store.set_change_state(change_id, "failed", ["apply failed: fixture"], NOW)
    return change_id


def _approval(
    gate: Gate, change_id: str, *, approver: str = "approver-x", generation: int = 1
) -> tuple[dict[str, str], str]:
    body = {
        "change_id": change_id,
        "expected_generation": generation,
        "approver_principal": approver,
        "policy_version": "1",
    }
    raw = json.dumps(body, sort_keys=True).encode()
    sha = hashlib.sha256(raw).hexdigest()
    gate.content.put_document(raw, sha, body, "urn:stg:approval", NOW)
    token = issue(
        SECRET, principal=approver, audience="gateway-admin", scopes=["stg:admin"], expires_at=2**31
    )
    return {"id": f"approval-{change_id}", "version": "1", "sha256": sha}, token


def _reservation(gate: Gate) -> dict[str, Any] | None:
    return gate.store.get_control_reservation(BENCH)


# --- criterion: overlap-proof scope (run refused; no lease, key or run) ----------


def test_run_start_refused_on_unresolved_change(gate: Gate) -> None:
    change_id = _failed_change(gate)
    with pytest.raises(errors.OperationFailure) as exc:
        _start(gate)
    fail = exc.value.failure
    assert fail.code == "policy_denied"
    assert fail.message == (
        f"change_inhibited: bench {BENCH} is inhibited by unreconciled"
        f" change {change_id} in state failed"
    )
    assert gate.store.list_run_states(BENCH) == []  # no run row
    assert gate.worker.submitted == 0  # no dispatch
    assert _reservation(gate) is None  # in-flight record released on refusal
    assert gate.store.current_generation(BENCH) == 1  # untouched


def test_sibling_apply_refused_and_stays_proposed(gate: Gate) -> None:
    _failed_change(gate)  # the blocker
    sibling = gate.ops.change_submit(_admin(), "sub-sibling", BENCH, "trip_reset", TARGET, 1, "r")
    sibling_id = str(sibling["change_id"])
    ref, token = _approval(gate, sibling_id)
    with pytest.raises(errors.OperationFailure) as exc:
        gate.ops.change_apply(_admin(), "apply-sibling", sibling_id, 1, ref, token)
    assert exc.value.failure.code == "policy_denied"
    assert "change_inhibited:" in exc.value.failure.message
    assert gate.ops.change_get(_admin(), sibling_id)["state"] == "proposed"  # not turned failed
    assert gate.store.current_generation(BENCH) == 1


# --- criterion: gate-before-lease (a refusal consumes no lease) ------------------


def test_gate_runs_before_lease_consumption(gate: Gate) -> None:
    _failed_change(gate)
    lease = gate.ops.lease_create(_control(), BENCH, "lease-req", 1, 60000)
    lease_id = str(lease["lease_id"])
    with pytest.raises(errors.OperationFailure) as exc:
        _start(gate, lease_id=lease_id)
    assert exc.value.failure.code == "policy_denied"
    state = gate.store.connection.execute(
        "SELECT state FROM leases WHERE lease_id = ?", (lease_id,)
    ).fetchone()
    assert state is not None and state[0] == "active"  # NOT consumed by a refused start


# --- criterion: conservative fallback when disjointness cannot be proven ---------


def test_opaque_affected_control_falls_back_to_bench_wide(gate: Gate) -> None:
    # A non-trip change whose target reference is opaque: its affected control
    # cannot be resolved, so the gate falls back to bench-wide inhibition.
    gate.store.put_change("chg-opaque", BENCH, "package_admission", "{}", 1, "r", NOW)
    gate.store.set_change_state("chg-opaque", "failed", ["fixture"], NOW)
    with pytest.raises(errors.OperationFailure) as exc:
        _start(gate)
    assert exc.value.failure.code == "policy_denied"
    assert "change_inhibited:" in exc.value.failure.message


# --- criterion: opaque-reference refusal (an unresolvable request is not safety) -


def test_opaque_request_reference_refused(gate: Gate) -> None:
    _failed_change(gate)  # a resolvable blocker
    ghost = {"id": "ghost-binding", "version": "1", "sha256": "f" * 64}  # not in the store
    with pytest.raises(errors.OperationFailure) as exc:
        _start(gate, binding_ref=ghost)
    assert exc.value.failure.code == "policy_denied"
    assert "change_inhibited:" in exc.value.failure.message
    assert gate.store.list_run_states(BENCH) == []


# --- criterion: stale UI state is not authority ----------------------------------


def test_stale_client_view_does_not_release_inhibition(gate: Gate) -> None:
    """A client that read the change while it was ``proposed`` (its stale
    rendered view) must be refused once the committed record is ``failed``:
    the seam reads committed state, never the presented view."""
    change = gate.ops.change_submit(_admin(), "sub-stale", BENCH, "trip_reset", TARGET, 1, "r")
    change_id = str(change["change_id"])
    stale_view = gate.ops.change_get(_admin(), change_id)
    assert stale_view["state"] == "proposed"  # what the client rendered
    gate.store.set_change_state(change_id, "failed", ["late failure"], NOW)
    with pytest.raises(errors.OperationFailure) as exc:
        _start(gate)
    assert exc.value.failure.code == "policy_denied"
    assert "change_inhibited:" in exc.value.failure.message


# --- the guard reads UNRESOLVED state: a reconciled change stops inhibiting ------


def test_reconciled_change_does_not_inhibit(gate: Gate) -> None:
    change_id = _failed_change(gate)
    gate.store.connection.execute(
        "INSERT INTO change_reconciliations (change_id, request_key, body_sha256, reason,"
        " evidence_ref_json, reconciled_by, approver_principal, reconciled_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (change_id, "rk-1", "b" * 64, "verified", "{}", "ops", "approver", NOW),
    )
    run = _start(gate)
    assert run["state"] == "accepted"


# --- overlap in both arrival orders, and the in-flight record's lifecycle --------


def test_overlap_change_first_refuses_run_and_sibling_apply(gate: Gate) -> None:
    """Change first: once the change is unresolved, BOTH a run start and a
    sibling apply are refused — the ordering of those two does not matter."""
    _failed_change(gate)
    with pytest.raises(errors.OperationFailure) as run_exc:
        _start(gate)
    sibling = gate.ops.change_submit(_admin(), "sub-overlap", BENCH, "trip_reset", TARGET, 1, "r")
    ref, token = _approval(gate, str(sibling["change_id"]))
    with pytest.raises(errors.OperationFailure) as apply_exc:
        gate.ops.change_apply(_admin(), "apply-overlap", str(sibling["change_id"]), 1, ref, token)
    assert run_exc.value.failure.code == apply_exc.value.failure.code == "policy_denied"


def test_recovery_is_order_independent_for_start_and_apply(gate: Gate) -> None:
    """Whichever control was in flight when the process died, recovery closes
    it consistently: an abandoned apply's change becomes unknown; an
    abandoned start's change-less record just clears. Neither wedges."""
    gate.store.put_change("chg-crash", BENCH, "package_admission", json.dumps(TARGET), 1, "r", NOW)
    # Order A: an apply was in flight (names the change).
    gate.store.reserve_control(BENCH, "tok-apply", "change_apply", "chg-crash", NOW)
    # Order B: a start was in flight (names no change).
    gate.store.reserve_control(BENCH, "tok-run", "run_start", None, NOW)
    recovered = gate.store.recover_abandoned_controls(LATER)
    assert recovered == ["chg-crash"]  # only the change-named record recovers a change
    assert gate.ops.change_get(_admin(), "chg-crash")["state"] == "unknown"
    assert _reservation(gate) is None  # both records cleared; no wedge


def test_run_start_records_and_releases_in_flight(gate: Gate) -> None:
    run = _start(gate)
    assert run["state"] == "accepted"
    assert _reservation(gate) is None  # released once the run row is durable
    assert gate.worker.submitted == 1


def test_apply_records_and_releases_in_flight(gate: Gate) -> None:
    change = gate.ops.change_submit(_admin(), "sub-ok", BENCH, "trip_reset", TARGET, 1, "r")
    change_id = str(change["change_id"])
    ref, token = _approval(gate, change_id)
    applied = gate.ops.change_apply(_admin(), "apply-ok", change_id, 1, ref, token)
    assert applied["state"] == "applied"
    assert _reservation(gate) is None  # released after the terminal write
