# author: Stephen Eaton
"""Issue #696 wave 2: the per-bench control in-flight record.

A run start and an administrative apply record their in-flight work in one
per-bench table before the effectful step (ADR 0395 Accepted amendment,
Reservation). The record is durable evidence, not a lease and not a
winner-deciding lock: the proven admission contract (the single-writer write
gate, the generation compare-and-swap and the state-conditional outcome
write) already arbitrates two concurrent appliers, and a first-reserver-wins
lock would invert that contract. What the record adds is recovery — a process
killed mid-effect leaves the row, and startup
(``Store.recover_abandoned_controls``) turns the change it names into
``unknown`` before any admission, then clears the table.
"""

from __future__ import annotations

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS bench_control_reservations (
        token TEXT PRIMARY KEY,
        bench_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        change_id TEXT,
        recorded_at TEXT NOT NULL
    )
    """,
)
