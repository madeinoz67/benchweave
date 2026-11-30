# 0395. Inhibit bench control on unresolved administrative changes

- **Status:** Accepted (subject to the accepted amendment below)
- **Date:** 2026-11-30
- **Issue:** #395
- **Deciders:** Architect bot (proposed), repository owner (approval)

## Context

The interface contract requires a failed or uncertain administrative application to leave an explicit `failed` or `unknown` record and inhibit affected control until reconciliation. The current implementation records the terminal outcome but does not make it authoritative outside the apply path:

- `src/benchweave/interfaces/operations.py:Operations.change_apply` records `failed` or `unknown`, but it reads only the targeted change and does not inspect sibling changes on the bench.
- `src/benchweave/interfaces/operations.py:Operations._assert_bench_acceptable` gates run acceptance on leases, live runs, binding identity and runnability. It does not inspect administrative change state.
- `src/benchweave/state/store.py:Store.get_change` reads by change ID. The store has no per-bench change enumeration, although `src/benchweave/state/migrations/v2_interfaces.py` stores `bench_id` and `state` on every change.
- `src/benchweave/interfaces/ui_admin.py:AdminRoutes.acknowledge_change` is explicitly session-local and makes no seam call. It cannot release an authoritative control gate. The durable change remains `failed` or `unknown` after acknowledgement.
- `src/benchweave/interfaces/operations.py:Operations._record_change_outcome` and `Store.set_change_state(..., only_if_state="proposed")` deliberately preserve terminal change evidence. Reconciliation must not rewrite that evidence.

Codanna reports one caller of `_assert_run_runnable`, `Operations._assert_bench_acceptable`, and two direct test callers of the operations-layer `change_apply`. The REST adapter calls the same operations method under the process-wide write gate. No open gateway pull request touched `operations.py`, `store.py`, or the interface corpus when this decision was prepared. No SDK change is required.

Acceptance criteria:

- **AC-1:** A run start on a bench with an unresolved `failed` or `unknown` change is refused synchronously with a typed refusal naming the inhibiting change.
- **AC-2:** Applying a different change on that bench is refused even with otherwise valid independent approval. The stale-render reproduction must fail before generation changes.
- **AC-3:** The store can enumerate changes for one bench, and the interface decision defines how unresolved records are recognized.
- **AC-4:** Durable reconciliation makes the record non-inhibiting without erasing its original terminal outcome; the next run start or apply is no longer refused for that record.
- **AC-5:** Inhibition uses `policy_denied` with a `cross_constraint_violation:` message, matching the existing tripped/run-policy refusal family.

**Requirements covered:** n/a (no PRD) · **Not met by this decision:** n/a

## Competency questions

The model must answer these questions from durable state alone:

1. Does this bench have any unresolved `failed` or `unknown` administrative change?
2. Which change ID and state inhibit a refused operation?
3. Was a terminal change reconciled without rewriting its original outcome or reasons?
4. Who reconciled it, who independently approved that action, when, why, and against which immutable evidence?
5. Does replaying the same reconciliation request return the same result without writing twice?
6. Do run start and sibling apply become admissible immediately after reconciliation, subject to their other existing gates?

The lightest structure that answers these questions is a one-to-zero-or-one append-only reconciliation record related to an immutable terminal change. A new change state is not sufficient because it would replace the terminal fact the contract requires the gateway to retain.

## Decision

Add a bench-wide authoritative gate for unresolved `failed` and `unknown` changes. Add an append-only `change_reconciliations` relation and a REST-only `change_reconcile` operation in a copied interface `0.1.2` corpus. Reconciliation preserves the original change state and reasons, requires independently authenticated approval plus an immutable evidence reference, and is committed atomically with its idempotency key.

The gate runs before run request acceptance, lease consumption, apply approval verification, dispatch, or generation change. It names the oldest unresolved change in stable `(created_at, change_id)` order and returns `policy_denied` with a `cross_constraint_violation:` message. The reconciliation operation itself is the only administrative mutation exempt from this gate.

## Options considered

Risk is doubled because this controls whether work may resume on a bench after an uncertain administrative outcome. Scores are 1–5; the weighted maximum is 100.

| | Option A: append-only reconciliation | Option B: overwrite with `reconciled` state | Option C: gate without a reconciliation API |
|---|---|---|---|
| Approach | Separate immutable reconciliation row; gate unresolved terminal changes | Move the change from `failed`/`unknown` to `reconciled` | Gate on every `failed`/`unknown`; clear only by direct store intervention |
| Touches | Interface corpus, migration/store, seam, REST/UI adapters, tests | Interface state enum, store/seam, adapters, tests | Store query, seam gates, tests |
| Interface changes | Add `change_reconcile`; add optional reconciliation projection | Add `reconciled` to the change state and a mutation route | No public reconciliation contract |
| Migration / rollback | Additive v9 table and index; disable new route/gate, retain audit rows | Existing rows unchanged; rollback must interpret rewritten terminal rows | Remove gate; no schema rollback |
| Main risk | Wider change, but evidence and authority remain explicit | Erases whether the application failed or was unknown | Can permanently wedge every control path and requires unsupported database surgery |
| Size | L | M | S |
| Risk / Standardisation / Supportability / Security / Cost | 5 / 4 / 5 / 4 / 2 | 2 / 2 / 3 / 3 / 4 | 1 / 4 / 1 / 3 / 5 |
| Weighted score | **91** | 47 | 40 |

Option B loses because terminal outcomes are load-bearing evidence and existing guarded writes intentionally make them immutable. Option C loses because a fail-closed gate without a supported, audited release path is an operational deadlock, not reconciliation.

## Contracts

### Interface corpus

Copy `standards/interface/0.1.1/` to `standards/interface/0.1.2/`; do not edit or remove either predecessor. Update governance and corpus manifests through the existing standards tooling.

Add REST-only operation `change_reconcile`:

```text
POST /v1/admin/changes/{change_id}/reconcile
permission: admin
success: 200 {ok: true, data: change}
```

Request body, closed to unknown fields:

```text
request_id: string
reason: non-empty string
evidence_ref: {id: string, version: string, sha256: 64 lowercase hex}
approval_ref: {id: string, version: string, sha256: 64 lowercase hex}
approver_token: string
```

The detached approval document must bind `change_id`, the terminal `state`, `updated_at`, `evidence_ref`, and the reconciling principal. The authenticated approver must match the document and must differ from the reconciling principal. The evidence and approval references resolve through the existing content store before the reconciliation row is written.

Extend the change result with optional field:

```text
reconciliation: {
  reason: string,
  evidence_ref: {id, version, sha256},
  reconciled_by: string,
  approver_principal: string,
  reconciled_at: RFC 3339 timestamp
}
```

`state` remains exactly `proposed | applied | failed | unknown`. A present `reconciliation` is valid only with `failed` or `unknown`. A second, non-identical reconciliation returns `conflict`; an identical request replay returns the original projection.

### Store

Add migration v9 with:

```text
change_reconciliations(
  change_id TEXT PRIMARY KEY,
  request_key TEXT NOT NULL UNIQUE,
  body_sha256 TEXT NOT NULL,
  reason TEXT NOT NULL,
  evidence_ref_json TEXT NOT NULL,
  reconciled_by TEXT NOT NULL,
  approver_principal TEXT NOT NULL,
  reconciled_at TEXT NOT NULL
)
idx_changes_bench_state_created ON changes(bench_id, state, created_at, change_id)
```

No foreign-key pragma is introduced. The writer verifies that the target change exists and is `failed` or `unknown`, then inserts the request key and reconciliation row in one `BEGIN IMMEDIATE` transaction. This avoids the existing `accept_request` → durable-target crash window.

Add these name-for-name store contracts:

```python
Store.list_changes(
    bench_id: str,
    *,
    states: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]

Store.get_change_reconciliation(change_id: str) -> dict[str, Any] | None

Store.find_change_reconciliation(
    request_key: str,
) -> dict[str, Any] | None

Store.reconcile_change(
    change_id: str,
    request_key: str,
    body_sha256: str,
    reason: str,
    evidence_ref_json: str,
    reconciled_by: str,
    approver_principal: str,
    now: str,
) -> AcceptResult
```

`list_changes` orders by `created_at, change_id`. An empty `states` tuple returns an empty list; `None` returns all states. `reconcile_change` returns `AcceptResult(outcome="accepted" | "duplicate", run_id=change_id)`, raises `Conflict` for request-key/body mismatch or an already reconciled change, and raises `ValueError` for an unknown or nonterminal change.

### Operations

Add:

```python
Operations._inhibiting_change(
    bench_id: str,
    *,
    excluding_change_id: str | None = None,
) -> dict[str, Any] | None

Operations._assert_change_control_available(
    bench_id: str,
    *,
    excluding_change_id: str | None = None,
) -> None

Operations.change_reconcile(
    identity: Identity,
    request_id: str,
    change_id: str,
    reason: str,
    evidence_ref: dict[str, Any],
    approval_ref: dict[str, Any],
    approver_token: str,
) -> dict[str, Any]
```

`_inhibiting_change` reads `Store.list_changes(bench_id, states=("failed", "unknown"))` and returns the first record without a reconciliation. `_assert_change_control_available` raises:

```text
policy_denied
cross_constraint_violation: bench <bench_id> is inhibited by unreconciled change <change_id> in state <state>
```

`Operations._assert_bench_acceptable` calls the assertion before lease consumption and before the request key is filed. `Operations.change_apply` first preserves its existing `not_found` and non-`proposed` answers for the targeted record, then asserts availability while excluding that target ID, before approval verification and before the outcome-recording `try` block. A refusal therefore does not turn the untouched proposed correction into another failed change.

`Operations._change_projection` adds the optional reconciliation object from the store. `change_reconcile` computes the scoped request key and canonical body digest first. A matching row from `Store.find_change_reconciliation` returns the original projection before revalidating approval freshness; a body mismatch returns `conflict`. A first request validates the new corpus operation, verifies terminal state, content-addressed evidence and independent approval, then calls the atomic store writer. It never changes generation or the original change row.

### Logs and events

Log one structured reconciliation record keyed by `change_id` and `request_id`, without tokens or document contents. Do not add an event kind in this increment: the current event schema has no reconciliation event, and inventing one would couple this safety gate to a second public vocabulary. `change_get` is the authoritative read until a separately versioned event decision exists.

## Implementation tasks

One task is one commit. Each proving test must fail on the pre-change tree.

| ID | Goal | Files in scope | Contract satisfied | Proving test | Depends on | Parallel-safe |
|---|---|---|---|---|---|---|
| T1 | Publish interface `0.1.2` with `change_reconcile` and the optional reconciliation projection | `standards/interface/0.1.2/**`, `standards/standards-manifest.json`, `standards/corpus-manifest.json`, `scripts/standards/docs-literal-baseline.json`, generated validation report | Interface corpus | `scripts/architecture/check_interface.py`; standards dependency and literal tests accept `0.1.2` and reject malformed reconciliation bodies | — | yes |
| T2 | Add per-bench enumeration and its serving index | `src/benchweave/state/migrations/v9_change_reconciliation.py`, `src/benchweave/state/migrations/__init__.py`, `src/benchweave/state/store.py`, `tests/unit/test_store_v2.py`, `tests/unit/test_store_hygiene.py` | `Store.list_changes` and `idx_changes_bench_state_created` | Seed two benches and mixed states; prove filtered stable order and `EXPLAIN QUERY PLAN` uses the new index | — | yes |
| T3 | Add atomic append-only reconciliation storage | `src/benchweave/state/store.py`, `tests/unit/test_store_v2.py`, `tests/faults/test_state_recovery.py` | `get_change_reconciliation`, `find_change_reconciliation`, `reconcile_change`, immutable terminal row | Kill/refuse within the transaction; prove neither partial request key nor partial reconciliation survives, replay is one row after approval expiry, and original state/reasons are unchanged | T2 | no |
| T4 | Enforce bench-wide run/apply inhibition and expose the seam reconciliation operation | `src/benchweave/interfaces/operations.py`, `src/benchweave/interfaces/validation.py`, `tests/unit/test_seam_admin.py`, `tests/control/test_record_lane.py` | Operations contracts and typed refusal | AC-1/2 stale-form tests: no run row, request key, lease consumption, dispatch, generation bump, or sibling state rewrite; reconciliation makes both attempts pass their inhibition gate | T1, T3 | no |
| T5 | Wire REST reconciliation and replace session-only acknowledgement with the durable operation | `src/benchweave/interfaces/rest.py`, `src/benchweave/interfaces/ui_admin.py`, `src/benchweave/interfaces/ui_routes.py`, `src/benchweave/interfaces/ui_refusals.py`, `src/benchweave/interfaces/ui_templates/**`, `tests/integration/test_rest_routes.py`, `tests/integration/test_interface_parity.py`, `tests/interfaces_ui/test_ui_admin_inhibited.py`, `tests/interfaces_ui/test_ui_admin_apply.py`, `tests/interfaces_ui/test_ui_admin_browser.py` | REST route, durable UI release path, projection | POST reconcile is REST/schema-valid and idempotent; a new session sees the reconciliation; stale apply refuses before reconciliation and succeeds only after durable reconciliation | T4 | no |

**Waves:** Wave 1 = T1, T2 · Wave 2 = T3 · Wave 3 = T4 · Wave 4 = T5.

## Review focus

- A replayed run request filed before reconciliation must not bypass the gate; `run_start` replay semantics stay unchanged for requests already accepted, while a never-accepted request is gated.
- Reconciling one change must not clear another unresolved change on the same bench; the next stable blocker must be named.
- An apply inhibited before dispatch must leave the proposed correction proposed; the proving test must detect accidental `_record_change_outcome` execution.
- A reconciliation request crash must not leave an idempotency key without its reconciliation row; the fault test must kill inside the transaction.
- A session or stale page must not be authority; browser tests must reopen in a fresh session and derive the released state from `change_get`.

## Stability boundaries

- Do not change `Operations.change_submit`, `Operations.change_apply`, or `Operations.run_start` public signatures.
- Do not change the four-state change vocabulary or rewrite terminal change state/reasons.
- Do not change generation arithmetic, request replay for already accepted runs, lease ownership/consumption order, dispatch handlers, or package/configuration/trip semantics.
- Do not edit or delete interface `0.1.0` or `0.1.1` bytes or their corpus-manifest rows.
- Do not add an MCP administration tool, a new event kind, an SDK change, a dependency, or a UI-only authorization gate.

## Consequences

Control fails closed at the authoritative seam and remains recoverable through a durable, independently approved action. Original failure/uncertainty evidence stays intact, and every release of inhibition is attributable and replay-safe.

The change is larger than a query-only gate because it closes the operational release path at the same time. Interface `0.1.2` becomes the active corpus version, the store gains one history table and one index, and the UI acknowledgement changes from session presentation to a real administrative mutation.

## Rollback

Before deployment, revert T5 through T1 in reverse order. After a database has migrated, disable the `change_reconcile` route and inhibition gate together, return the active interface pointer to `0.1.1`, and leave the additive v9 table/index in place; do not delete audit rows or rewrite schema history. A later forward fix may read the retained reconciliations. Never roll back only the reconciliation route while leaving the gate active, because that recreates Option C's permanent wedge.

## Accepted amendment and governed reconciliation contract

Owner ruling: 2026-11-30, Orca item 144 and [Gate 1 record](https://github.com/madeinoz67/benchweave/issues/395#issuecomment-7267593345). This section supersedes the earlier blanket bench scope, refusal reason, and implementation sequencing wherever they differ.

**Inhibition.** Resolve the affected control from authoritative committed metadata. Inhibit overlapping control. Use bench-wide inhibition only when disjointness cannot be established. The shared admission seam returns existing `policy_denied` with stable reason `change_inhibited` before lease consumption, request admission or apply effects. Read, stop, cancellation and protection remain available. A refused sibling apply does not become another failed change.

**Reservation.** New control admissions and administrative apply share an atomic per-bench reservation. Record the reservation before external effects and do not hold the SQLite transaction across I/O. A crash or ambiguous completion recovers as unknown before the next conflicting admission. Validate generation and scope under the same authority that admits or refuses the operation.

**Reconciliation.** Use the dedicated REST `change_reconcile` operation above through a governed successor interface contract. A normal change submission or UI acknowledgement cannot reconcile. Bind the separately authenticated approval to the original change ID and terminal revision, current bench generation, affected scope, evidence digest and reconciling principal. Evidence must attest the verified state for the full scope being cleared. If the scope cannot be proved, require evidence for the bench-wide blocker. Validate the generation and original record again in the writer transaction. Commit idempotency and the append-only reconciliation row together. A replay with the original digest returns the original verdict. Any mismatch or stale approval writes no release. Keep the original terminal state and reasons and clear only the blocker named by the reconciliation. Other blockers and protections remain active.

**Publication and tests.** The interface successor must specify the operation, request and result schemas, approval and evidence binding, failure mapping and compatibility before the runtime waves begin. Preserve released corpus bytes. The standards coordinator confirms the successor version and governs publication, including standards-governor review and corpus checks. The version above is a candidate until that review. Prove restart recovery, overlapping start and apply in both orders, scoped and bench-wide refusal, stale or partial evidence refusal, exact replay and unchanged audit history. The ADR approval does not substitute for landing the governed interface contract.
