# author: Stephen Eaton
"""Issue #696 wave 1: append-only change reconciliation and the per-bench
change index.

``change_reconciliations`` relates one immutable terminal change to its one
reconciliation (ADR 0395): the original change row keeps its ``failed`` or
``unknown`` state and reasons, and the release of inhibition is a separate
row that is never rewritten. The relation is created here so the schema
history carries no second migration for it; the writer lands with the
runtime waves.

``idx_changes_bench_state_created`` serves the per-bench enumeration that
the run/apply gate rides — ``bench_id`` filter, unresolved-state filter,
in ``(created_at, change_id)`` order — pinned by EXPLAIN QUERY PLAN in
``tests/unit/test_store_hygiene.py`` (an index that exists but is not used
fails that pin).
"""

from __future__ import annotations

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS change_reconciliations (
        change_id TEXT PRIMARY KEY,
        request_key TEXT NOT NULL UNIQUE,
        body_sha256 TEXT NOT NULL,
        reason TEXT NOT NULL,
        evidence_ref_json TEXT NOT NULL,
        reconciled_by TEXT NOT NULL,
        approver_principal TEXT NOT NULL,
        reconciled_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_changes_bench_state_created"
    " ON changes (bench_id, state, created_at, change_id)",
)
