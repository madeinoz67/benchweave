# Hard invariants

Testable assertions a PR must never violate. Anchors are on `main`. When an anchor's line
number drifts, the symbol name is the source of truth — re-locate by grep, don't trust the
number. If the live code disagrees with an assertion here, the code wins: flag the stale
invariant, don't enforce it.

Format: **[ID]** assertion — `file:anchor` — *why it matters / what breaks if violated.*

These start life anchored on module contracts (docstrings that state behavior as a
promise) and the architectural decision record (`docs/smart-test-gateway-decisions.md`
A01–A14). When a review fixes or sharpens one, append the amendment with its evidence
rather than rewriting the history — that is how this file earns trust.

---

## Control & execution invariants

- **[CTL-1]** The protective deadline is fixed at the FIRST entry to protecting —
  `entered_at_ns + safe_transition.max_duration_ms` of monotonic time — and is never
  extended and never restarted; later entries append reasons only —
  `src/benchweave/control/protection.py`. *A14: repeated trips cannot restart a protective
  deadline. A re-arming transition is an unbounded one wearing a timer.*
- **[CTL-2]** Every safe action is dispatched under `min(action timeout, remaining
  protection budget)`, and final verification polls the bench signals until the whole
  conjunction holds CONTINUOUSLY for `stable_for_ms` within that budget — `protection.py`.
  *Nothing outruns the protective budget, and "safe now" means "stably safe", not "safe at
  the instant of the last poll".*
- **[CTL-3]** Safe actions are the policy's own protective authority, admitted with the
  policy at commissioning time with literal arguments, and are dispatched WITHOUT
  re-evaluation against the body's allow rules — `protection.py`. *The shutdown path must
  not be vetoable by the rules that govern productive work; a policy check that could deny
  the safe transition is a fuse that blows by design.*
- **[CTL-4]** `check_allowed` is deny-by-default and the executor consults it before EVERY
  state-changing dispatch: allowed only when at least one allow rule matches the actual
  device and the exact action id (invoke), parameter (write) or format (capture — the
  third allow-rule kind, issue #176 increment 2), and every matching rule's constraints
  hold conjunctively — no order-dependent overrides. Rejections carry
  machine-matchable prefixes (`no_matching_rule:`, `input_constraint:`, `value_constraint:`
  and the capture family's `capture_constraint:`)
  — `src/benchweave/control/policy.py` `check_allowed`. *An allow-list cannot be widened by
  rule ordering, and a refused action must be greppable in evidence.*
- **[CTL-5]** The executor answers every re-entry from the occurrence ledger without
  re-dispatching, appends one step event per occurrence, and runs under a fixed monotonic
  body deadline — `src/benchweave/control/executor.py`. Capture occurrences join the
  mint-retained-invalidated id mold (issue #176 increment 2): the host-minted
  `cap:{run_id}:{step_id}{.index-suffix}` id is retained in the ledger entry's
  `issued_ids` and invalidated when the capture's operation does not succeed — a failed
  or policy-denied capture can never leave a live id behind. *A06: physical work is never
  repeated because its acknowledgement was lost; the ledger is the only "did this happen"
  authority.*
- **[CTL-6]** Every invoke input, every write value and every read parameter flows through
  `resolve_value` BEFORE the policy check and before dispatch; `$stg_ref` resolves as an
  RFC 6901 pointer with exact types against earlier successful results only — `executor.py`
  `resolve_value`. *Values the policy checked are the values that get dispatched, and a
  reference cannot smuggle type coercion past admission.*
- **[CTL-7]** Semantic admission enforces step-ID uniqueness across the whole procedure
  (nested blocks included) and lexical scoping of result references: a step may reference
  an earlier sibling of its own block or the visible prefix inherited from enclosing
  blocks — never a later sibling, never itself, never a step inside a branch body from
  outside it, never a repeat iteration's results from outside the loop or from another
  iteration. `$stg_issue` appears only at invoke input keys the role's device descriptor
  marks issued for that exact action. Capture steps carry literals only (the corpus's
  closed branch admits no reference positions), and their admission-time descriptor
  mirror refuses `capture_undeclared:` when the bound device does not declare
  `artifact_writer` with `capture_formats`/`capture_limits`, a declared format, or limits
  covering the requested `sample_count`/`max_bytes` —
  `src/benchweave/control/semantics.py`. *Scoping is what makes a bounded, reviewable
  procedure language out of JSON (A12); a reference that can see sideways or forwards is
  an unreviewable one, and a capture an unqualified device cannot serve is refused at
  admission rather than at dispatch.*
  Amendment (2026-10-12, issue #445): the admission-time descriptor mirror family gains
  the read row — `state_changing_read:` refuses a read step bound to a device whose
  read verb declares `side_effect: state_change` (the projected
  `read_side_effect`/`state_changing_reads` facts, CON-10's amendment), mechanising
  the execution contract's prose exclusion of state-changing core reads from
  procedures. The refusal triggers on the verb flag (an over-classified verb is
  excluded equally); the per-parameter set rides the message. The capture mirror's
  posture carries over: an unbound role is left to `unbound_role:` and no allow-rule
  kind is added (CTL-4 stands; per-parameter read allow rules are the #445 design's
  D4 deferral, riding a future execution-contract revision).
- **[CTL-8]** Monitoring wraps every plugin dispatch with a tick before and after, slices
  every monotonic wait at the bench poll cadence, and stays single-threaded and
  deterministic on the injected clocks. A condition violation during the body blocks the
  NEXT dispatch as a protective failure (the body ends `tripped`); a cancellation in the
  accepted-but-dispatchable window blocks it the same way (`cancelled`) —
  `src/benchweave/control/coordinator.py`. *A violation must never be observed and then
  worked around; it ends the body.*
  Amendment (2026-10-22, issue #533; narrowed by the 2026-10-22 refute fold): the
  block is the mechanism, not the definition — a violation observed during the body
  ends the body `tripped` whatever the dispatch ordering. When no next dispatch
  exists to refuse (the violation is first observed by the final action's
  post-dispatch tick, `_MonitoringPlugin.dispatch`'s post-dispatch arm, or the
  post-body tick in `_run_and_record`), the coordinator's body truth takes `tripped`
  over the executor's `completed`. The bound, stated precisely: an observed violation
  ALWAYS appears in the record and ends the body `tripped`, UNLESS a principal cancel
  latched first in the final-dispatch window (the tick evaluates the cancel before
  the signals and the cause latch is first-wins) — then the outcome follows the
  cancel window's own mapping and the violation rides as an appended reason, never
  erased. `completed` is the only body outcome that maps to `passed`, pinned by test
  so a second passed-producing row reddens instead of silently falsifying this
  sentence. Uncertain, failed, timed-out and cancelled bodies are untouched — the
  cause stays an appended reason, never a reclassification. Pinned by
  `tests/faults/test_protection.py`.
- **[CTL-9]** One coordinator owns one run end to end — idempotent request acceptance,
  semantic admission, the run lease, run creation, monitored body, protective transition on
  ANY body end, terminal record, durable events, lease release. A run found at recovery
  records `interrupted`; it never fabricates a terminal outcome, and the protective
  transition still applies — `coordinator.py`, pinned by `tests/faults/`
  (`test_protection.py`, `test_state_recovery.py`). *A12: all endings require the approved
  safe transition; terminal pass requires verified final safety. An interrupted run
  reported as anything else is a lie in the evidence record.*
  Amendment (2026-10-08, issue #422 increment 3 — the supervision design record's §6
  rider): the supervision ladder never writes terminal records — only the coordinator's
  §5 ending or a recovery-shaped sweep do (the stop-time sweep
  `interrupt_queued_at_stop`, scoped to the #156 queued-ghost leg under the worker pickup
  gate — never the lease/reclaim/reconcile legs, whose predicates assume a dead host);
  a PLAIN stop over any live run is a typed refusal naming the run. Pinned by
  `tests/cli/test_lifecycle.py` (L2's refusal-is-never-a-terminal-write, L3b's
  one-writer-per-run) and `tests/faults/test_lifecycle_faults.py`.
  Amendment (2026-11-08, issue #513): the worker's poison guard is a third
  terminal-record writer — recovery-shaped (`finalize_poisoned_run`: the #260/#534
  judge, the run's own version's schema, the recovery evidence refs), written on the
  worker thread BEFORE the terminal projection close, judgeable cohort only
  (containment and access failure write nothing — the #507 boundary holds), never over
  a record that already exists (`_finish_run` re-raises a non-Exception pending after
  `finalize_run`, so the poison arm regularly fires with the true record landed; the
  no-write return is load-bearing, not defensive), `outcome_unknown`/`unknown` with the
  `run_worker poison:` reason first — the restart-scoped `interrupted` vocabulary stays
  the sweeps' own. A record-write failure changes nothing about the outcome, the
  projection close or the drain (A07). Pinned by
  `tests/faults/test_worker_poison_record.py`.
  Amendment (2026-10-21, issue #506): no exception class skips the ending's own
  protection half either — `engine.enter` in `_finish_run` carries a
  BaseException-width belt in the body belt's exact shape (monitor teardown in a
  finally; a synthesized `unknown` safe state — the transition did not complete —
  with the open reason prefix `uncaught_protection_exception:`; record, finalize
  and release proceed; a non-Exception pending re-raises after the record lands,
  and a body-belt non-Exception pending is never displaced by a later protection
  Exception). Engine-local Exception-width containment covers the transition's two
  plugin dispatch sites AND their result processing: a safe action that raises or
  returns a malformed object records `INTERNAL_ERROR: …` and the remaining actions
  still dispatch; a signal read that raises or returns a malformed object is a
  failed read → an invalid signal, one derivation covering verify reads and
  monitor ticks (a persistent failure yields `unknown`, never `verified`). The
  run-record schema is
  untouched — reasons are open strings and `ProtectionResult.actions` never enters
  the record. Pinned by `tests/faults/test_protection.py` (issue #506's
  raising-safe-action, raising-verify-read and belt rows, alongside the L2-F1(c)
  body pin and the unchanged returned-failure row).
- **[CTL-10]** A run start over a `gateway_owned` procedure requires the commissioned
  unattended grant — `commissioning.modes` contains `"unattended"` with a passing
  `unattended`-category evidence row — and every run's window
  (`acceptance + max_body_ms + max_protection_ms`, caller-supplied `now_wall` — never an
  ambient clock read) cannot exceed `commissioning.expires_at` (a window ending exactly
  at expiry admits — the contract's boundary is "cannot exceed", not "must end before");
  a `manual`-mode start requires a presented lease. Refusals are typed
  (`unattended_grant_absent:`, `unattended_evidence_failed:`, `qualification_expired:`,
  `qualification_window_exceeded:`, `manual_lease_required:`) and are raised at the seam
  (best-effort, inverted-guard — an UNSTORED bench, descriptor, procedure or
  commissioning document skips the seam's whole pre-check, grant included: the #260
  floor's own skip family, the worker layer remaining authoritative — before lease
  consumption; the seam evaluates the grant but not its scope — `procedure_refs`
  containment is the worker pin lattice's `pin_absent:`, and a lease presented on a
  seam-accepted start the worker will refuse is consumed for that doomed run, the
  unstored-binding path's own disclosed shape) and authoritatively at the worker, over
  one helper (`_check_unattended_grant`, `src/benchweave/control/documents.py`) called
  at both layers — the issue #260 two-layer shape; pinned by
  `tests/control/test_unattended_grant.py` (refusal matrix + seam/worker byte-parity +
  neutralized-gate controls + the real-worker pins; the datetime comparisons ride the
  fail-closed typed clause, fold arms included). The gate does NOT check the seven base evidence categories
  (the offline census's job), does not detect relevant-change invalidation before expiry
  (no mechanism; design deferral D3), and adds no mid-run expiry timer — the
  acceptance-time window arithmetic makes a compliant start unable to straddle expiry, and
  the run lease stays the binding budget. *A02: the grant is commissioned qualification,
  never inferred; A04: pure arithmetic on declared values, and no client can silently
  promote an ordinary operation to autonomous execution; A12: the procedure cannot rewrite
  its operating envelope — the grant lives outside it, in the commissioning document.*

- **[CTL-11]** *(2026-10-08, issue #422 increment 3 — the supervision design record's §6
  new invariant.)* The supervision ladder is outcome-blind by construction: no rung
  writes or rewrites a terminal record and none is an outcome authority — rung 2 QUOTES
  the coordinator's own terminal record verbatim with its source named
  (`terminal_observed` carries `source: "coordinator_terminal_record"`, an observation,
  never an authority); a PLAIN stop over a live run is a typed refusal
  (`stop_refused_run_active:`) naming the run; the pidfile is a signaling handle whose
  verdicts yield to the store hold, never override it — `src/benchweave/supervision.py`
  (the protocol: identity lattice, doorbell, journal), `src/benchweave/interfaces/
  supervision.py` (the daemon surface), `src/benchweave/cli/lifecycle.py` (the verbs and
  the SIGKILL rung), pinned by `tests/cli/test_lifecycle.py` +
  `tests/faults/test_lifecycle_faults.py` (arms L2/L5/L6/L9). *CTL-9's writers-only
  clause made structural for the process level: a stop that manufactured an outcome
  would launder the exact ambiguity the run record exists to preserve, and a signaling
  handle that overrode the hold would put a second coordinator's veto in a sidecar
  file.*

- **[CTL-12]** *(2026-10-28, issue #568 — the gateway provider-runtime design
  record's §4 new invariant.)* A provider-declaring device's run is granted a
  provider transport only when the seven-fact conjunction holds: the declared
  triple is exactly an admitted triple with an unexpired approval; the run's
  whole window (`now_wall + max_body_ms + max_protection_ms`, caller-supplied
  values — never an ambient clock read) cannot exceed the approval's
  `expires_at`; the connection key resolves to exactly one commissioned USB
  identity (serial mandatory — wrong-device ambiguity unrepresentable at the
  schema level) not shared with any other connection; and a runtime whose op
  table covers the admitted grammar's every op is constructed. Refusals are
  typed (`provider_grant_window_exceeded:`, `provider_grant_endpoint_absent:`,
  `provider_grant_endpoint_conflict:`, `provider_runtime_op_unsupported:`,
  `provider_runtime_backend_missing:`, `provider_runtime_device_unavailable:`)
  and land at two layers (seam best-effort over stored documents — an
  UNSTORED pinned contract keeps the #260 inverted-guard skip — and worker
  authoritative), the #260/#316 shape. The transport's life is the run's
  life; the run lease remains the binding budget (STO-4 unchanged). Beneath
  the bridge's existing envelope the runtime never fabricates and never
  retries (REG-2's posture), and the two energising ops (`set_bitmode`,
  `reset_device` — the classification is a module constant) land their intent
  row BEFORE the driver call, refusing `provider_runtime_audit_refused:` when
  it cannot land, except under `protect:` where the safe action dispatches
  and the disclosure flushes at close (A07's own carve-out). The run stream
  records the grant's facts (`provider_granted`, beside `devices_pinned`).
  Pinned by `tests/control/test_provider_grant_window.py` (window arithmetic,
  seam/worker parity, inverted guard) + `tests/unit/test_provider_runtime.py`
  (grant construction, ladder, intent-first) +
  `tests/integration/test_provider_runtime_run.py` (Metric A over the
  scripted driver double, B0-B5 controls) +
  `tests/unit/test_provider_connections.py` (the connections document,
  presence rule, identity-only schema). *A02: the grant is commissioned
  identity plus arithmetic on declared values — nothing is inferred; A04: no
  client can reach the transport, the wire surface for provider ops does not
  exist; A07: intent that cannot be recorded is not actuated.*

- **[CTL-13]** *(2026-11-09, gateway issue #604 — the GW-1 design record's §4.6
  new invariant; the ruling on SDK issue #589.)* A dataset-shaped invoke result is
  admitted only by the host's own admission validation on the result — identity
  against the host-minted id, idempotency, the pinned measurement schema, the
  M-check subset, artifact routing through the staged writer, the dataset-kind
  evidence row — the same pipeline `dataset_publish` runs; it is never laundered
  as a plain result and never accepted unvalidated
  (`src/benchweave/content/dataset_services.py` `DatasetAdmission.admit`, reached
  from the bridge's invoke result gate in `src/benchweave/host/otdp_bridge.py`).
  Admission failure is the typed invalid-result refusal; a resource-condition
  admission failure is the classified lane refusal and the session survives.
  Pinned by `tests/unit/test_otdp_bridge.py` (GW-1 arms 1–8) +
  `tests/unit/test_dataset_services.py` (the one-core arm). *A dataset enters the
  run's record only through the host's validation and persistence, whichever side
  of the adapter boundary initiated it. The guard proves validation-and-persistence
  provenance, not measurement authenticity: a schema-valid manifest of invented
  values passes both entrances, exactly as a published one did before — adapter
  values were never verified against the physical world.* *Amendment (2026-11-09,
  gateway issue #606): the identity term is enforced against the controller's mint
  record for the operation (`dispatch_state(operation_id)["dataset_id"]`), never
  the `context.dataset_id` attribute the adapter holds and can rewrite; the mint
  record is the admission identity's only source, and a manifest matching a
  rewritten context attribute but not the mint refuses. Before the amendment the
  refusal already said "host-minted" while the compared value was caller-supplied —
  an operator reading a refusal was told the host had checked a minted id when it
  had not; the reroute makes the existing sentence true rather than changing it.
  The policy is the one capture evidence already pins (`record_evidence` writes
  under the host-held session context key, "never a caller-supplied one") —
  dataset identity now matches the pattern capture evidence already used.*
  *Amendment (2026-11-09, gateway issue #606 HIGH-1, the mint-door fix): the
  mint domain is append-only by MEMBER CALL — `mint_payload_id` refuses an
  operation with no host mint, so no state a member call creates can introduce
  an id the host did not dispatch. Scoped to member calls, NOT to Python itself:
  adapters are trusted, unsandboxed Python (the bridge module's stated boundary),
  so an adapter that reaches the controller object directly and calls the host's
  own `mint_dataset_id` sits outside this control and outside its threat model —
  stated here so the sentence cannot be read as a sandbox claim. The adapter's
  inability to choose its dataset id is enforced in the INTRODUCTION sense only:
  no id the host did not mint can be filed under. The SELECTION sense remains open and is NOT claimed: during
  operation X's execute the adapter may still publish under a PAST,
  minted-but-unadmitted operation of the same run. M10 binds only where the
  named action's pinned input schema declares `configuration_id` or
  `acquisition_id`; M11 binds only artifact-backed variables, and the
  selecting adapter can satisfy it itself (staging under the named operation
  is legal); an inline-value manifest under an action declaring neither field
  therefore has no structural bound. Pinned by
  `test_gw1_arm2c_operation_rewrite_poisons` +
  `test_payload_create_outside_a_minted_operation_refuses`; the
  dispatch-bound-identity design is the named completion of the selection
  sense.* *Amendment (2026-11-09, gateway issue #610, the re-mint merge): a
  re-mint of an operation id MERGES rather than replaces — `mint_dataset_id`
  keeps an existing record's `payload_ids`, `finalise_records` and `admitted`
  and refreshes only the correlation pair (action, resolved input) that M10
  reads. The reachable re-mint is the protective transition's stable name
  (`protect:<action id>`), dispatched once per run over a controller that
  outlives runs, so a replacing assignment orphaned any still-open payload and
  dropped the records M11 cross-checks. Refusal was rejected on A04 grounds:
  a raise exits the bridge's dispatch before `execute`, so the physical safe
  action would never run from the second run onward, making controller
  bookkeeping a veto over protection. Cost accepted: a genuinely fresh
  dispatch reusing a live id inherits the registries, and no in-tree caller
  does that (executor ids are occurrence-keyed; the protective re-mint passes
  byte-identical policy-declared action and input). Pinned by
  `test_gw1_arm_610a_remint_preserves_the_operation_registries`. Second cost,
  disclosed by the refute pass rather than by this amendment's first draft: the
  R10 payload classification now reaches across runs — an exception stamped with
  a PRIOR run's payload id classifies as payload-originated during a later run's
  dispatch, so it takes the contained abort path where it previously poisoned the
  session. Contained rather than poisoned is the safer direction, and the stamp
  cannot be forged from outside trusted Python (the boundary `capture_store`'s
  own docstring declares), but the widening is named here rather than left to be
  discovered later.*

## State & persistence invariants

- **[STO-1]** The store is single-writer SQLite — WAL journal, `synchronous=FULL`,
  explicit transactions. Timestamps are caller-supplied (no clock reads) and no device,
  network or plugin I/O lives in the store — `src/benchweave/state/store.py`. *Determinism
  and testability: anything that can read a clock or a socket cannot be replayed.*
- **[STO-2]** Sequence authorities (per-bench lease sequence, per-stream event sequence)
  are assigned under `BEGIN IMMEDIATE`, making them monotonic and gap-free by construction
  — `store.py`. *Event-stream consumers can rely on "no number was ever skipped or
  reused"; a gap-free sequence is what makes a missing event detectable as a fault rather
  than an artifact.*
- **[STO-3]** One coordinator per store file, enforced by an exclusive `flock` on
  `<db>.hold`: live gateways hold it for their app lifespan; every StoreHold site —
  the gateway itself, setup, report, retention (read-only), dispose (write), backup,
  restore — acquires
  the same lock and REFUSE, naming the holder, while a live coordinator
  owns it. The lock itself — never the lockfile body — is the truth —
  `src/benchweave/state/hold.py`. *A03's one-active-procedure rule needs exactly one
  writer; `flock` dies with the process, so a crashed gateway can never leave a false
  "held" behind.*
  Amendment (2026-10-08, issue #422 increment 3 — the supervision design record's §6
  rider): the supervision file family (`<dir>.pid` / `<dir>.stop` / `<dir>.log` /
  `<dir>.supervision.jsonl`) derives from the SAME resolved-sibling rule as
  `hold_path` (`state.hold.sibling_path`, the one derivation behind the family — a
  directory swapped by `restore` can never strand a live sidecar reference, and one
  resolved directory derives one family under every spelling); `stop`/`status` treat
  `daemon_holds` as the truth and the pidfile as the signaling handle — a pid/hold
  disagreement is a typed desync (`supervision_hold_desync:`), never an override; a
  gateway-label holder is distinguished from at-rest holders by the hold body's LABEL
  (the label-first cross-check). The sibling-name collision class (a data dir X beside
  a DIRECTORY named `X.pid`/`X.stop`/`X.log` refuses the open with EISDIR after hold
  acquire — the preexisting `X.hold` shape, surface ×4 with the family) is named here,
  not discovered later.
  Amendment (2026-10-09, issue #422 increment 4 — the doctor+logs design
  record's §4 rider): `doctor` and `logs` are read-only, non-hold-taking
  readers of the store-at-rest and the supervision family — doctor's
  store read is the `verify`-precedent `mode=ro` SQLite probe, deliberately
  NOT an at-rest hold acquisition, so triage works while a live
  coordinator holds the store; neither writes any supervision or
  benchweave-owned file (the `mode=ro` probe may materialize the empty
  SQLite sidecar pair `-shm`/`-wal` — `verify`'s own at-rest behavior,
  already tolerated by atrest `_UNLISTED_OK`).
- **[STO-4]** The run's bench lease is held as `run:{run_id}` with expiry =
  acceptance + max_body + max_protection; binding takes `expires_at` and `now_wall` as
  caller-supplied values and never reads a clock — `src/benchweave/control/binding.py`,
  `coordinator.py`. *A04: bounded continuity is arithmetic on declared values, not on
  ambient time; the run's authority expires exactly when its declared budget does.*
- **[STO-5]** Every disposition execution is ONE `BEGIN IMMEDIATE` transaction
  carrying its complete audit record — the invocation row, one audit row per disposed
  governed row (its decision envelope canonical-JSON content-addressed through
  `put_artifact` inside the same transaction, digest pinned in the row), the guarded
  exact-row deletions (rowcount-checked), and reference-checked artifact GC (live
  references: `evidence.artifact_id`, `capture_staging.artifact_id`,
  `dispositions.decision_artifact_id` — the historical `deleted_artifact_id` is a
  record, never a reference). A committed deletion without its audit row is
  unrepresentable; `review`-tier rows are never deleted; the
  dispositions tables have no delete path — `src/benchweave/state/dispositions.py`,
  `src/benchweave/cli/dispose.py`, pinned by `tests/cli/test_dispose.py` +
  `tests/faults/test_disposition_faults.py`. *Decision 8's sequencing invariant and
  A07 made structural: audit capacity is not a dependent of the action, it is the
  action's transaction.*
  Amendment (2026-09-25, issue #199 — the archive tier): the outcome vocabulary
  gains `'archived'`, and the ONE transaction covers both tiers of a mixed
  invocation (a crash or refusal disposes nothing of either). An archived row's
  envelope carries the four archive fields (`archived_artifact_id`,
  `archived_byte_length`, `archive_destination`, `archive_verified_at`) **iff**
  its outcome is `'archived'` (the two-shape rule: delete-tier envelopes stay
  byte-identical to v6's 19-field canonical form; one field-set derivation shared
  by writer and recomputation). `deleted_artifact_id` is NULL and
  `deleted_byte_length` 0 on archived rows (nothing was destroyed), and
  `archived_artifact_id` is a **record, never a live reference** — the archived
  twin of `deleted_artifact_id`'s grammar: counting it in the GC would keep every
  archived artifact in the store forever and defeat the move. Archived rows are
  still deleted from their governed tables by the same guarded deletes (archive
  relieves the G3 ledger exactly like delete); only with `--archive-target` does
  an overdue archive-tier row execute — without one it stays `blocked_archive`,
  never deleted.
- **[STO-6]** An archival disposition stages every archived object at the
  destination and re-verifies it against its content address — re-read from the
  destination, fsynced — BEFORE the store transaction opens; a crash may leave
  the destination over-preserved (verified objects no committed trail row
  references), never the trail referencing bytes not verified present at the
  destination by the executing process; re-runs are idempotent
  (content-addressed objects verify-and-skip; committed rows cannot be
  re-selected) — `src/benchweave/cli/dispose.py` (`_stage_archive_objects`,
  `_place_object`, `_write_archive_manifest`), pinned by
  `tests/cli/test_dispose.py` + `tests/faults/test_disposition_faults.py`.
  *Why: the offline filesystem is outside the SQLite transaction, so ordering —
  not atomicity — is what makes the move's crash story honest; A06's
  evidence-over-assertion applied to a filesystem claim. Boundary (disclosed):
  the trail proves the copy at `archive_verified_at`, not destination health
  afterwards — `--verify-archive` re-proves on demand; destination-byte
  verification never trusts a write syscall's return or the trail's recorded
  length.*

## Contracts & standards invariants

- **[CON-1]** Every admission input is decoded with the exact-byte JSON decoder and
  digest-verified (`expected_sha256`, `max_bytes`) before any schema validation; rejections
  carry machine-matchable prefixes (`schema:`, `digest_mismatch:`, `pin_absent:`) —
  `src/benchweave/control/documents.py` `AdmissionRejected`,
  `src/benchweave/content/json_document.py` `load_document`. *A14: the interface preserves
  original document bytes for digest verification — validation operates on the bytes that
  were pinned, not on a re-serialization of them.*
  Amendment (2026-09-19, issue #63): device descriptors — previously "no vendored schema,
  minimal structural check" — now validate against the **active vendored OTDP descriptor
  schema** at admission (packaged-first via `contract_family`, active version derived from
  the vendored standards manifest, never a hardcoded gateway constant; the schema's
  `otdp_version` const enforces corpus alignment). Exact-byte decode and digest pins
  unchanged; see CON-10 for the projection.
  Amendment (2026-09-20, issue #85): startup/bootstrap joins execution and recovery as the
  third admission caller — `bootstrap.admit_fixture_lattice` (the recovery path's
  resolution+admission body, extracted) runs before any store write, so a lattice that
  fails admission refuses gateway startup (`startup_admission_rejected:` carries the typed
  prefixes; uvicorn fails the lifespan) leaving the store untouched — no bench row, no
  device row, no content row, no generation bump. Device rows iterate the bench's pinned
  set through the CON-10 projection (descriptor-id keying preserved); the descriptor
  family stays cache-only in the content store and meets the gate when a binding pins it.
  Amendment (2026-09-23, issue #147 increment 3): descriptor admission gains the provider
  rows — the census mirror (`_check_provider_mirror`, the SDK's five refusals
  refusal-for-refusal and in order, over the two-layer known-features union:
  corpus-derived layer 1 swept from the vendored tree + host-admitted layer 2 — the
  union serves the `unknown_otdp_feature:` closure ONLY; admission proof is the
  triple row below, which never consults the union), the
  descriptor-relative pin verification (`_verify_provider_pin`: strict no-follow, hash,
  exact-byte decode — strict UTF-8, BOM/UTF-16 refused there — the vendored provider
  schema resolved manifest-derived, grammar meta-validation, kind uniqueness,
  reserved-seven disjointness, the identity equalities plus the declaration-agreement
  pair), and the gateway-only admission row (`provider_not_admitted:`: exact triple,
  approval expiry judged against a caller-supplied `now_wall` — A04 arithmetic, a missing
  `now_wall` refuses — and the S12-extended `connection_key` binding). The
  machine-matchable refusal set gains the six SDK prefixes riding inside the existing
  family prefixes (`provider_transport_undeclared:`, `provider_feature_missing:`,
  `unknown_otdp_feature:`, `provider_contract_missing:`,
  `provider_contract_hash_mismatch:`, `provider_contract_invalid:`) plus the
  gateway-owned `provider_not_admitted:`. Provider documents and the operator's
  `transport-settings.json` (validated before any descriptor is projected, identity-only
  by schema — `src/benchweave/control/provider_settings.py`) decode through the
  exact-byte decoder; the settings validator's own prefixes (`settings_schema:`,
  `settings_digest_mismatch:`) join the same list.
  Amendment (2026-09-26, issue #215, parent #203): under multi-version serving the
  descriptor's own `otdp_version` pin selects the vendored schema — the pin's bytes,
  not the active's — resolved from the CARRIED set (retained ∧ in-range; a yanked
  pin stays conforming, so the resolution domain is the carried set, never the
  served set). LANDED NOW on the SDK side: `benchweave_sdk.validate_descriptor`
  validates a pinned descriptor against the pinned version's digest-verified
  bytes; a pin outside the carried set refuses `version_not_served:` carrying the
  five VR-37 fields; a retired identifier refuses `retired_identifier:` (distinct
  from `version_unknown:`); a yanked pin validates with a deprecation warning
  naming the derived move-to. The same per-pin selection at GATEWAY admission
  (`control/documents.py`, whose descriptor validator is active-only at this
  slice) lands with slice 3 and becomes true then (CON-12's disclosure style;
  design §4 Slice 3 names it) — at this slice a 0.2.0-pinned descriptor is
  SDK-validate-clean and gateway-refused by the ACTIVE schema's const. Exact-byte
  decode, digest pins, and every existing prefix unchanged.
  Amendment (2026-09-27, issue #217 — slice 3 LANDED): the gateway half is true
  now — `_descriptor_validator(version)` resolves the pin's own digest-verified
  bytes (cache keyed by corpus directory + schema filename); classification is
  the Q6 table (`classify_descriptor_pin`: served → conforming; yanked →
  conforming with the recorded deprecation warning naming the derived move-to;
  retained-out-of-range → non-conforming, loaded only behind a recorded
  per-device operator acknowledgement naming that pin — the refusal carrying
  `operator_ack_required:` with `standard_nonconforming:` and the five VR-37
  fields; retired/never-carried → `retired_identifier:` / `version_unknown:`).
  The gateway deliberately splits the SDK's `version_not_served:` fold three
  ways (the resolver's documented convergence); the census pins the split. The
  pairwise bench check refuses a device outside the bench's execution version's
  declared cross-constraint range (`cross_constraint_violation:`, naming both
  versions and the row's evidence) — an ack authorises the otdp-window load,
  never the execution runtime interface. `AdmittedDocuments.pins` is the
  admission-record surface; run evidence carries the pins + classes as the
  run stream's first event (`devices_pinned`, digest-covered by the terminal
  record's `events:{run_id}` ref — the run-record document itself is
  schema-frozen); the API view derives the class at the projection and logs a
  non-conforming derivation server-side (the wire's device object is
  contract-closed; the wire field lands with the next interface bump).
  Amendment (2026-09-28, issue #220, parent #203 slice 6): under
  per-document execution pinning, the bench document's own
  `contract_version` selects the vendored execution corpus version all
  five documents validate against — the pin's digest-verified bytes,
  never the ambient composition's (the descriptor lane's VR-13 rule
  applied to the lattice; classification is the same Q6 table re-keyed to
  `standard="execution"`, the standard riding the classification cache
  key so otdp and execution never share an entry). The Q6 classes and
  prefixes apply verbatim (`version_unknown:` / `retired_identifier:` /
  `standard_nonconforming:` with the five VR-37 fields); a non-conforming
  execution pin refuses OUTRIGHT — the acknowledgement authorises
  otdp-window loads, never the execution runtime interface — and an
  unclassifiable pin keeps the composition posture (the schema's own
  const error names it). The pairwise cross-constraint check reads the
  BENCH'S PINNED version, not the composition directory's name (a
  version with no row constrains nothing it has no evidence for).
  Running is a composition-version fact, not the pin's: a run start over
  a non-active-pinned lattice refuses `execution_version_not_runnable:`
  before any device plan or bridge is constructed (the terminal record's
  `contract_version` is the record lane's literal — E1 threads it); a
  pinned-old lattice still validates and loads at startup (the
  procedure-author story). Exact-byte decode, digest pins, and every
  existing prefix unchanged.
  Amendment (2026-09-29, issue #260, the record lane — superseding the
  #220 amendment's "Running is a composition-version fact" sentence
  in-place above; append-only history): Running is an
  IMPLEMENTED-DIALECT fact, not a composition-VERSION fact — the
  composition's cross-constraint row governs every run's device pins
  whatever the lattice pins (`_check_run_floor`, two layers one rule one
  vocabulary: the §5 seam pre-check is the wire-visible early refusal,
  best-effort over stored documents, the worker check over the full
  admission result is authoritative; both call the one helper; a
  rowless composition asserts no floor — the honest negative per-version,
  admission's own doctrine extended to running). Terminal records carry
  the run's own validated execution version, stamped from and validated
  against the PINNED version's digest-verified run-record schema
  (`_versioned_schema_path` — the corpus row exists for both served
  versions; the const-stamp derivation generalizes from the composition's
  schema to the version's schema, and a differing lattice version rides
  the record's reasons as `implementation_disclosure:`). Recovery
  terminalizes era runs against their own version — doc-first (the stored
  binding document's const, digest-pinned bytes), echo-judged fallback
  when the doc is absent (carried dialects thread, caller data does not),
  disagreement and unjudgeable doc const contained under
  `recovery_execution_version_unresolved:` with NO record;
  `recovery_execution_version_not_runnable:` retires with the skip that
  emitted it and `execution_version_not_runnable:` retires with the guard
  that emitted it. CTL-9 unchanged: era records are
  `interrupted`/`unknown`; recovery never resumes bodies, never
  dispatches.
  Fold clarification (2026-09-29, issue #260 fold): the containment
  denominator is {doc/echo disagreement, an unjudgeable OR const-less doc
  const, or a terminalization failure (per-run, never startup)}. The
  doc-absent echo is judged THREE ways: carried → the era record;
  retired-but-RETAINED → the era record stamped from the retained bytes
  (a later retirement neither flips an era run to a composition stamp nor
  wedges it — copy-never-move keeps the directory); no retained bytes →
  caller data, the composition record exactly as before. The
  doc-resolved path stamps the record's binding block FROM THE DOCUMENT,
  so a record self-consistently names one artifact and a disagreeing
  carried echo rides as `implementation_disclosure:`, not as a silent
  contradiction. The seam's classification refusal (step 2) is DECIDED —
  `_refuse_execution_pin` fires it at the POST — and the floor shape-gates
  every raw pin before the interval comparator (typed-or-pass, never
  ValueError).
  Fold clarification (2026-10-22, issue #534, pre-PR fold F1): the third
  leg splits by WHAT THE FAILURE IS EVIDENCE OF. version_unknown (no
  retained bytes) stays the composition record. Retained-but-untrustworthy
  bytes (corpus_file_unpinned / corpus_pin_mismatch — durable facts about
  the bytes — and any refusal prefix the split does not name, fail-closed)
  is decision-level containment under recovery_execution_version_unresolved:
  — no record, the #507 projection close. An ACCESS failure (permission,
  IO, an unparseable corpus manifest — the verification machinery could
  not serve the corpus, which is no evidence about the schema bytes) is
  NEITHER: the run is left untouched and unreported under
  recovery_corpus_access_failed: — no record, no containment, no
  projection close — and the next sweep recovers it once the environment
  is repaired; while the condition holds the bench stays unavailable with
  the run unrecorded, deliberately (the #507 close is irreversible over a
  live row; CTL-11's refuse-rather-than-lie governs, not #507).
  Corrupt content is never silently absent; a broken environment never
  becomes a bench fact.
  Issue #507 (2026-10-21): a contained run's queue projection closes
  ``terminal`` at the recovery sweep that contains it, with NO durable
  record (the interface's recovery loop owns the projection; the wire
  reads ``outcome_unknown``/``unknown``/``terminal_record: null`` — the
  frozen contract's terminal-evidence-gap shape). The §5 busy oracle
  releases; CTL-9 is untouched — no terminal record is written, so no
  outcome is invented; the closed row is the queue's own view, never a
  record. The same reporting covers a per-run terminalization failure
  (fold row 7's except): the record stays absent there too. The
  containment log line stays the operator's evidence; a terminal
  projection over a contained run is never re-judged by later sweeps
  (the live-row skip), so corpus repair does not retro-terminalize it.
- **[CON-2]** The digest pin lattice between the execution-contract documents is verified
  at admission; the fixture lattice moves in lockstep (`fixtures/registry/` ↔
  `scripts/registry/build_fixtures.py` ↔ `catalogue.json` ↔ the digest-pinning tests),
  pinned by `tests/contract/test_registry_fixtures.py`. *A pin that lags the bytes it names
  is silent drift: yesterday's guarantees presented as today's.*
- **[CON-3]** The 17 MCP tools are vendored-exact: each registered via
  `mcp.tool(fn, name=..., description=...)` with `parameters`/`output_schema`/annotations
  pinned to the vendored corpus verbatim; the function signature remains only the callable.
  fastmcp signature inference must never define the wire schema (pydantic never emits an
  empty `required` and unconditionally prunes unreferenced `$defs`) —
  `src/benchweave/interfaces/mcp.py`. *The vendored `mcp-tools.json` is the authority
  (A09); schema inference drift would put the gateway out of conformance with its own
  standard.*
- **[CON-4]** Vendored trees resolve packaged-first (`benchweave/_vendored/` via hatch
  `force-include`), dev-checkout fallback — one source of truth, no copies under `src/` —
  `src/benchweave/vendoring.py`; `make check-sdk-standards` (CI `gates` job) refuses drift
  between the main-repo standards, the SDK lock and the vendored tree. *Two copies of a
  standard disagree the moment one is edited; the check keeps the disagreement out of
  `main`.*
  Amendment (2026-09-23, issue #158): the same gate carries the manifest
  `sdk_compatibility` mirror ↔ SDK-lock comparison (CON-12) — the mirror is
  a derived copy whose authority stays with the lock.
  Amendment (2026-09-26, issue #215, parent #203): the round-trip gate additionally refuses
  served-set disagreement (`served_set_drift:`) and dependency-policy mirror disagreement
  (`policy_mirror_drift:`) across manifest ↔ export ↔ SDK lock ↔ vendored tree, offline on both
  sides. The SDK-side load path carries the same discipline inward: every document the SDK
  serves is digest-checked against its lock row at load — planted or unrecorded vendored bytes
  refuse `vendored_digest_mismatch:` by name (issue #215 fix F1, wiring design §3.2's
  digest-checked load); a lock row whose vendored directory is missing refuses
  `served_set_drift:` instead of crashing the import. The gateway-side export/check path
  carries the mirror of the same discipline for the corpus itself: every carried
  version's corpus rows are compared against their corpus pins and a mismatch refuses
  `corpus_pin_mismatch:` (#215 fold-wave F-B) — a tampered superseded version can no
  longer export clean with the tampered digest as its authority.
- **[CON-5]** REST v1 and MCP share typed operation/result contracts and durable core run
  identity (A13: 20 REST operations, 17 MCP tools — three administration operations are
  REST-only by design). Transport adapters are adapters: behavior is pinned against the
  frozen contract (`standards/interface/0.1.0/interface-contract.md`), never against the
  sibling transport. *The WP07 lesson: a parity suite that compares REST to MCP proves
  only transport symmetry — both can carry the same wrong behavior invisibly.*
  Amendment (2026-10, G2 — the read-only UI design record): the `/ui` session adapter is
  a third transport over the one seam. Every `/ui` route derives its caller's `Identity`
  from the server-side session and nowhere else (CON-15; pinned by the session suite and
  I02's no-spoofing arms — no adapter code constructs an `Identity` outside the
  session-record mapping). Every seam `Failure` renders its own code through the §C.3
  row table (`interfaces/ui_refusals.py`) — the 14 codes where `Failure` objects exist;
  the session-refusal paths render their row with no correlation id, because no
  `Failure` was minted. I02's read-route half and the observe-no-control pin landed with
  G2b; I09's cursor half landed with G2c's bridge — the bridge's listing cursor is
  server-held, and no `/ui` response body, page or stream, carries a cursor-shaped
  value). The device page's reading-tile composition may read the
  single-writer store read-only (admitted documents, retained evidence rows
  and their digest-verified artifacts) for rendering data the frozen seam
  cannot enumerate; authorization, refusals and cursors remain seam-mediated,
  the join is bench-scoped by construction, and every rendered value is
  digest-verified gateway evidence or the honest `Unavailable` —
  `src/benchweave/interfaces/ui_readings.py` (issue #369).
  Amendment (2026-10, G3 — the control design record for issue #304 §7, never landed
  with G3b and folded here with G4): the `/ui` control routes are one-operation
  translations over the same seam (GW-10's fixed eight; six in G3); session-side
  staging and held-lease state are presentation of this session's own seam responses
  — never an authority source, with every mutating POST re-validated by the seam;
  energy-removing actions render ungated and unconfirmed (§C.1 R-DEENERGISE-1), and
  the armed confirm re-evaluates its guards server-side at fire time (R-PROTECT-1)
  — `src/benchweave/interfaces/ui_control.py`, `src/benchweave/interfaces/ui_staging.py`
  (staging's module home since G3b's split; the record's own text predates the split).
  Amendment (2026-10, G4 — the administration design record, issue #305 §7): the
  `/ui` administration routes complete GW-10's eight (change_submit and change_apply,
  one operation each); the session change index is presentation of this session's
  own seam responses and never an authority source, with every mutating POST
  re-validated by the seam; the administrative apply re-evaluates its approval
  guards server-side at fire time (R-PROTECT-1; GW-71 — the approval document is
  re-read fresh, content-addressed and immutable, and a self-approval or a
  non-binding approval refuses pre-send with no seam call) —
  `src/benchweave/interfaces/ui_admin.py`.
  Amendment (2026-10, L4 — the class-reference gateway-runtime design record, gateway
  issue #463): the `/ui` adapter's G2 read-only device surface gains three composition
  capabilities behind the adapter boundary — the manifest's layout block composes the
  page's §E.1 sections (`ui_presentation.compose_layout_sections` over corpus-schema
  validated block data), a class-shaped descriptor with no admitted envelope derives
  its default presentation read-time (`presentation/classref.py` — read-time composition
  over admitted bytes plus digest-verified corpus bytes; the derived documents never
  enter the admitted store, and the page carries `data-bw-presentation-derived` plus a
  visible disclosure), and the gateway-owned panel registry
  (`presentation/panels.py` — ids map to gateway functions over composed page DATA; no
  plugin code executes, A05/NFR-S9 unchanged). All three stay read-only projections:
  no control authority, no dispatch, no admission act, no cursor.
  Amendment (2026-10, B4 fold — the composition inventory row the design record
  §4 promised): this row is the CON-5 composition inventory the design named; the
  three capabilities above are its entries, and the design record carries the dated
  addendum at its §12.
  Amendment (2026-10-17, issue #450 — the interface 0.1.1 revision): served
  behavior anchors to the ACTIVE corpus's output defs, not to the sibling
  transport. Run and lease output envelopes validate against the corpus
  ``*_output`` defs (row 4's mirror); the paged pages do too, and every paged
  response names its effective ``limit`` (one seam emission, both adapters pass
  the seam's page dict through); ``document_get`` and ``run_check`` name content
  origin (the ``origin`` twin — kind/basis, the gateway's derivation over stored
  state); device objects carry the same twin and the OTDP ``conformance`` object
  (CON-10's 2026-10-17 amendment). The corpus 0.1.1 copy carries the fields;
  the 0.1.0 tree stays digest-frozen.
  Amendment (2026-10, L5 — the §E.1 input trio, gateway issue #463): the layout
  consumption gains three disabled-control arms in
  `src/benchweave/interfaces/ui_presentation.py` `_section_children` — a layout
  node of kind `text`, `select` or `boolean` renders the read-only
  `bw-classref-control` span carrying its kind's class hook (`bw-text` /
  `bw-select` / `bw-boolean`), the field label, and the §C.2 `no-authority`
  disabled label. Same read-only posture as the L4 arms: zero enabled controls,
  no input/select/button element, no control authority across the boundary — the
  live trio partials render only in hosts that own staging (the SDK host's
  render lane), never in the gateway's read-only page.
  Amendment (2026-10-21, the plot-kind mirror — the #463 gap-2 mirror leg,
  gateway issue #521): the derived plot's kind follows the reference's
  page-template plot kind. The founding-class emission hardcoded
  `digital_lanes` until the 0.3.0 vocabulary; the mirror emits
  `time_series`/`waveform` per the reference — the per-slot dataset
  shapes, the (channel, quantity) variable ids, the readings-page
  observation expansion and the reading-tile layout strip all mirrored
  from `benchweave_sdk.classref` at the v0.18.0 pin, byte-pinned by the
  f6-smu fixture (B8). Same read-only posture as the L4 arms: since
  issue #525's OTDP 0.2.4 fix the committed corpus examples declare
  their readable parameters (every census pair derives and validates
  clean), while the zero-readable-parameters TOLERANCE stays a pinned
  behavior of `_resolve_parameters` (such a descriptor derives without
  the readings expansion and the validator reports exactly one
  `invalid_plot`; the SDK refuses the same shape at authoring time —
  the gate's mutation arm carries the recorded state), and an over-16
  analog y refuses typed
  (`classref_series_ceiling`) rather than emitting a manifest the schema
  would refuse diffusely — `src/benchweave/presentation/classref.py`.
- **[CON-6]** MCP auth is fail-closed at two layers — an `StgTokenVerifier` (FastMCP
  `TokenVerifier` over `benchweave.interfaces.identity.validate`) plus the layer beneath
  it — `src/benchweave/interfaces/mcp.py`. *An auth gap on the tool surface hands a caller
  the bench.*
- **[CON-7]** Corpus-manifest sha256 rows are machine-rewritten only by
  `benchweave.standards repin`, which rewrites existing rows' digests, never rows
  themselves (`path`/`source` byte-preserved, byte-identical formatter), refuses
  structural surprises fail-closed before any write, and verifies-but-never-rewrites
  superseded-version rows — `src/benchweave/standards/repin.py`, pinned by
  `tests/standards/test_repin.py`. *Without it, the next contributor's fastest path is
  another hand-splice, and the frozen-row guarantee lives only in prose.*
  Amendment (2026-09-23, the devstage design record): corpus rows carry a third
  fate — **dev** (repin-mutable while a head is open: the head's `standards/`
  paths join the regenerable set, so the edit → repin loop is the accumulation
  flow), deleted with their directory at promotion or abandonment. The
  "machine-rewritten only by repin" clause and the superseded-row freeze are
  unchanged. A dev row whose block is gone classifies frozen (the
  orphan-teardown catch); a leftover block after promotion refuses at load
  (`dev_target_not_greater`; the class-escalated form `dev_head_stale`); the
  active entry's version must be pure semver
  (`standards_entry_version_invalid`) — a `-dev` suffix there would add a
  release directory the train-window collector cannot count.
  Amendment (2026-10-01, issue #288 M1+M2): the promotion sweep's line
  rules are RULES, not tokens — admission is identity-residual equality
  (the same line with its version-like substrings moved), a VERIFIED
  PAIRED digest re-stamp (every digest on the line names a real file of
  the right tree AND, when the positional counterpart line also carries
  digests, the same relative path on both sides of the pair), or the
  sanctioned `validation-report.md` regeneration; CONTAINING a transition
  token admits nothing (the tokens are remediation vocabulary only).
  The no-record trigger gains its object-store derivation alongside the
  `-dev` citation: a retained version whose introducing commit's parent
  declared the standard's dev head at exactly `<version>-dev` requires
  its record even when the corpus rows cite a released predecessor (the
  laundered source); unresolvable history refuses
  `promotion_history_unavailable:` rather than silently passing, and a
  root that is not a git repository has no history to consult (the
  current-tree derivation governs there).
  Amendment (2026-10-03, issue #238): the standards-manifest load boundary
  refuses separator-spoofed and non-canonical normative rows in both the
  active and dev lists (`normative_path_escape:`), mirroring repin's
  row-path lexicon and exceeding it by the canonical-form identity
  (`posixpath.normpath(row) == row`; pathlib collapses `.` parts, so
  parts-based tests alone admit `./`-prefixed rows), because a row that
  dodges the `standards/` prefix dodges the corpus-pin second authority,
  and Windows-form or dot-segment rows resolve into the real tree where
  the export's basename mapping launders the bytes; committed bytes are
  canonical and carry none of these forms.
  Amendment (2026-10-04, issue #367 D1): the load boundary gains a
  corpus-rooted twin — `load_manifest_from_corpus` reads
  `<corpus>/standards-manifest.json` through the corpus twins' corruption
  wrap and the same parse core (`_entries_from_document`) `load_manifest`
  applies, so wheel-packaged consumers (the packaged root carries the
  manifest at its corpus root) cross the same discipline checkout
  consumers do — and the two RUNTIME normative-row resolvers (the ACTIVE
  descriptor schema via `documents._otdp_normative_path`; the vendored
  provider-contract schema via
  `provider_settings.provider_contract_validator`) route through one
  shared resolver (`normative_path_from_corpus`), so the refusal family
  (`normative_path_escape` and the structural set) now covers every
  runtime row resolution, not only the repo-rooted load. The sites' two
  private unresolved-name prefixes merge into the resolver's one
  vocabulary (`normative_document_unresolved`; plus
  `standards_entry_absent` and `normative_row_not_corpus` for a matched
  non-corpus row — the loader still admits non-corpus rows, the resolver
  declines to serve them). A clean `-dev`-segment row in an active list
  remains the deferred D2 form (issue #367 §10; amended trigger — the
  next head-opening train's merge). The resolver judges ROW trust only:
  runtime reads of the ACTIVE schema stay digest-unverified (the D4
  residual — row trust, not byte trust; the checker verifies pins at
  check time).
- **[CON-8]** The corpus identity block is closed-world and derived-checked against
  its machine authorities at every export/check — an unknown key is refused
  (`identity_key_unknown`; a new key is a standards-governance event, not an
  additive edit), `adapter_api` must equal the active OTDP descriptor schema's
  `$defs.adapter.properties.api_version` const (absence fails
  `identity_adapter_api_absent`; disagreement or a missing const fails
  `identity_adapter_api_mismatch`), and each standards-manifest id among
  otdp/registry/execution/interface must be declared in the block at exactly that
  manifest's version, with a standard the manifest does not carry refused
  (`identity_standard_absent` / `identity_standard_mismatch`) —
  `src/benchweave/standards/manifest.py` `validate_identity`, wired once in
  `export.py:export_bundle` after `validate_manifest`, with duplicate standard ids
  structurally unrepresentable past `load_manifest` (`standards_entry_duplicate`).
  The authorities are the schema const and the standards manifest; the identity block
  is a declaration that is verified, never trusted. *Without it the identity block
  stays decorative and the next reset sweep re-creates prose-vs-machine version drift
  main-side (issue #44: three doc surfaces carried a stale adapter API version with
  every gate green).*
  Amendment (2026-09-26, issue #215, parent #203): the identity block's
  authority and active-entry derivation are UNCHANGED. The served-set
  admission the design once named for `validate_manifest` is carried by its
  real mechanisms, not that function — `validate_manifest` pin-checks only the
  ACTIVE and dev normative paths, deliberately: its `repin.py` caller must keep
  admitting the tree repin is about to rewrite. The carriers are the
  export-time `validate_dependency_policy` (policy block against the retained
  tree: unresolved yank/retired entries, retired-active conflicts, and status
  conflicts refuse with `policy_*` prefixes), the export/check-time
  `validate_carried_corpus_pins` (every carried version's corpus rows against
  their pins; a mismatch refuses `corpus_pin_mismatch:` — #215 fold-wave F-B),
  the per-CARRIED-(id, version) row enumeration in `export_bundle`, and the
  bundle-bytes-to-pins pin
  `tests/standards/test_export.py::test_bundle_served_rows_match_corpus_digests`.
  Declarations verified, never trusted — unchanged.

- **[CON-9]** Derived-variable evaluation is a pure post-dispatch function of
  the plugin-returned dataset and the digest-pinned descriptor declaration:
  it never mutates plugin-returned data, never re-dispatches, appends
  variables carrying the closed `derivation` marker (expression + operand
  ids, verified against the parse — a forged marker refuses), emits
  structurally-unknown uncertainty and calibration, degrades elementwise
  failures (null operands, division by zero, non-finite results) as
  in-band partial/invalid variables with `null` elements — never
  `inf`/`NaN` — emits unresolved operands as invalid variables with EMPTY
  values (no element is fabricated for a shape that was never
  established) — and treats structural contradictions
  (derived-id collision, malformed or duplicate-variable-id dataset,
  dtype/shape disagreement, and `+`/`-` unit mismatch between
  identifier-leaf operand pairs — sub-expression and literal operands
  carry no trackable unit) as step failures (`DERIVATION_INVALID`, body `execution_error`, raw
  dataset kept in scope) — `src/benchweave/measurement/derivation.py`,
  `control/documents.py _check_descriptor`, `control/executor.py
  _apply_derivation`, pinned by `tests/unit/test_derivation.py`,
  `tests/faults/test_derivation_faults.py`,
  `tests/control/test_documents_derivation.py`,
  `tests/control/test_executor_derivation.py`, and the census execution in
  `scripts/architecture/check_devices.py`. *M15/S19; A02 (unknown is not
  fabricated qualification), A06 (loud structural refusal, in-band quality
  loss), A12 (declaration order is the evaluation order — the admission
  acyclicity check makes it total).*

- **[CON-10]** One descriptor dialect, projected (2026-09-19, issue #63): a device
  descriptor is a full-form OTDP document; execution admission validates it against
  the active vendored OTDP schema plus the S01/S02 semantic mirrors (the SDK's
  checks mirrored at the gateway — the SDK is not a gateway dependency, REG-4's
  read-not-import pattern), validates the gateway-owned `x-stg-issued-inputs`
  extension (shape, declared actions, and fields the target action itself
  declares in `input_constraints.properties` — an action with no declared
  properties names no issuable fields; refusal prefix `issued_map:`), and
  projects a total execution view (`{id, version = descriptor_version, profiles
  (absent → []), parameter names, actions + issued, derived_variables
  passthrough, artifact_writer permission flag, capture_formats/capture_limits
  when the descriptor carries BOTH capture keys — the projection's
  both-or-neither conjunction, not a schema-forced pairing: OTDP 0.2.2
  requires the pair only under the `capture` capability, so a half-declared
  surface is schema-legal and the gateway's conservative choice projects
  nothing}`) that binding, semantics and the
  coordinator read; the bench pin
  verifies against the RAW document's `id`/`descriptor_version` and the raw bytes'
  digest — `src/benchweave/control/documents.py` `_project_descriptor`. The slim
  list dialect (`id`/`version`/string-lists) is refused: `check`-clean is a
  necessary condition for admissibility. Gateway admission and `benchweave-sdk
  check` are pinned equivalent over the in-tree descriptor corpus × mutation
  matrix by `tests/sdk/test_descriptor_equivalence.py`, whose two sanctioned
  gateway-stricter cells are named there (the x- key, ignorable by contract, and
  the S02 array-form range the SDK's dict-only branch cannot reach on 0.2.0-valid
  documents); the census covers that corpus and matrix, not all possible
  descriptors. *Two gates built against two notions of "a descriptor" with no
  shared authority is how zero of four in-tree descriptors were both check-clean
  and admissible (#63 §1); one dialect plus a projection is the structural fix,
  and sim_scope admitting with zero byte changes was the proof the mechanism,
  not a rewrite, closed the fork.*
  Amendment (2026-09-23, issue #147 increment 3): the equivalence census extends to the
  provider lattice (the record §4 metric-1 fixtures: 4 valid + 8 single-fault, both legs
  in-process), and the sanctioned gateway-stricter cells grow to FOUR, each named in the
  census module docstring — `issued_map:`; `provider_not_admitted:` (admission is
  gateway-only: the SDK cannot see commissioned state, so no offline prefix exists);
  the strict-UTF-8 decode (a BOM'd or UTF-16 provider document whose pin covers its
  bytes is SDK-clean and gateway `invalid_json` inside `provider_contract_invalid:`);
  and the duplicate-key decode (a contract whose bytes carry a duplicate key is
  SDK-clean under `json.loads`'s last-value collapse and gateway-refused by the
  exact-byte decoder's `duplicate_key` gate — gateway-stricter is the honest
  direction: the reviewed bytes are the pinned bytes). Two alignment notes: the
  provider-pin read cap mirrors the SDK's 262144-byte bounded-read `INPUT_BYTE_LIMIT`
  (pinned equal across lanes; before the mirror the size window (262144, 1048576]
  admitted gateway-side only), and symlinked ANCESTORS of the descriptor's package
  are an environment-conditional divergence (the SDK's no-follow reader refuses them;
  the gateway checks sub-package segments — both hold strict no-follow inside the
  package).
  A set-equality arm pins the gateway's corpus-known feature derivation equal to the
  SDK's at the same vendored version (layer 1 of the two-layer union cannot drift
  silently). The projection itself is UNCHANGED: transport and provider stay
  unprojected; the grant seam (`build_capture_services`) re-derives the raw form by
  digest exactly as the permissions precedent does.
  Amendment (2026-09-26, issue #215, parent #203): "the active vendored OTDP schema" reads "the
  vendored OTDP schema of the descriptor's pinned carried version" wherever admission resolves
  it (carried, not served — a yanked pin resolves its schema too); the projection itself is
  unchanged; the equivalence census extends across the served set
  (clean cells + named faults per served version; the 28-cell mutation matrix remains
  active-version); the sanctioned gateway-stricter cells are unchanged and re-pinned per served
  version where they are version-sensitive (the strict-UTF-8 and duplicate-key decode cells are
  version-independent by mechanism). This amendment lands with slice 3 and becomes true
  then (CON-12's disclosure style; design §4 Slice 3 names it) — at this slice gateway
  admission still resolves the ACTIVE schema only and the census pins the active version;
  the slice-1 mechanism that IS landed is the SDK-side per-pin validation (CON-1's
  amendment).
  Amendment (2026-09-27, issue #217 — slice 3 LANDED): the census sweeps the
  served set on both lanes (34 clean cells over the native example sets of
  {0.2.0, 0.2.2}, per-version id-pattern fault arms, the 0.1.2 prefix-split
  cell, and a teeth arm re-deriving the pre-slice ACTIVE-const refusal);
  gateway admission resolves the PIN's schema (CON-1's landing note above);
  the 28-cell mutation matrix stays ACTIVE-version; the dialect test
  (`tests/contract/test_plugin_descriptor_dialect.py`) goes within-range
  (`lock == descriptor == a-served-pin`, VR-45) with the retired `== active`
  form kept visibly failing against an advanced fixture.
  Amendment (2026-10-12, issue #445): the projected view gains the read
  side-effect facts, in the capture-keys style — `read_side_effect` (the
  read verb's declared `side_effect`, the S20 maximum across parameters)
  and `state_changing_reads` (the sorted parameter names declaring
  `read_policy.side_effect: state_change`, always a list), both present iff
  the read verb is (absent ⇒ consumers treat the class as none). The
  semantic stage's mirror family gains the read row: `state_changing_read:`
  refuses a read step bound to a device whose read verb declares
  `state_change` — mechanising the execution contract's prose exclusion of
  state-changing core reads from procedures (`semantics.py`
  `_check_read_side_effect`, the `capture_undeclared:` posture: unbound
  roles left to `unbound_role:`, no allow-rule kind added — CTL-4 stands,
  per-parameter read allow rules are the design's D4 deferral). The
  coherence rule itself is corpus-side (S20, the OTDP 0.2.3 root
  conditional), so both per-pin checkers inherit it for free; the
  `state_changing_read:` refusal is gateway-only like `issued_map:` (the
  SDK has no procedure surface).
  Amendment (2026-10-13, issue #447): the projected view gains
  `adapter_configuration` — the declared `{id, path, sha256}` triples
  verbatim, present iff the descriptor declares the field (the
  capture-keys posture; a malformed shape projects nothing, no fact is
  granted by a malformed shape). The wire device object is unchanged
  (the interface contract does not move; the projection is internal).
  The admission-time mirror family gains the configuration row:
  `_verify_adapter_configuration` (a `_verify_provider_pin` sibling
  minus the exact-byte decode — configuration files are hash-verified
  opaque bytes, the inventory posture, NOT decoded documents; the CON-1
  family seam) refuses `adapter_config_invalid:` (shape, posture,
  duplicate id/path beyond byte-identity — S21), `adapter_config_missing:`
  (absent, symlink-crossing, uncontained, oversized, unresolvable) and
  `adapter_config_hash_mismatch:` (bytes vs the descriptor's pin). The
  loader gains the second gate: `_resolve_adapter_configuration` resolves
  every triple against the manifest-verified inventory before any plugin
  import — `adapter_config_not_in_bundle:` (the path the inventory does
  not carry) and `adapter_config_inventory_conflict:` (triple ≠
  inventory digest; the inventory bytes are already manifest-verified,
  so this IS the descriptor-vs-manifest double-pin drift — the §14
  addendum's fire-point reading of the design's §3.2/§3.3 prefix overlap).
  What it does NOT catch: a reviewed plugin still reads its own
  environment at runtime (the env sentence is authoring/review surface —
  design §3.1, risk 5's disclosed residual); the mirror verifies declared
  files only.
  Amendment (2026-10-17, issue #450 — the interface 0.1.1 wire field lands):
  the device object carries an optional ``conformance`` object — the Q6
  classification of the stored pin (``{otdp_version, status, conformance,
  deprecated, acknowledged}``, closed enums only; the free-form VR-37
  ``note`` never rides the wire — the operator log channel carries it).
  PRESENCE RULE: the field is served exactly when the descriptor row
  declares an ``otdp_version`` pin; legacy pre-dialect rows omit it (R10),
  and malformed governance bytes omit it with the existing named log line
  (the read path never crashes on governance bytes — fail-closed belongs at
  admission). One classify, two consumers: ``_device_conformance``
  (``operations.py``) serves the wire object and the VR-16
  unacknowledged-mismatch warning from a single
  ``classify_descriptor_pin`` call — the one authority admission enforces.
  ``device_get`` and ``device_list`` share the one projection site. This
  closes CON-1's 2026-09-27 parenthetical promise ("the wire field lands
  with the next interface bump" — that bump is 0.1.1).

- **[CON-11]** The OTDP validation report of the active version — its path is
  derived, never hardcoded: the live pin resolves
  `standards/otdp/<active>/validation-report.md` from the standards manifest
  (`_active_standard_dir`) — is machine-written by its own
  validator (`render_report` in `scripts/architecture/check_devices.py`; the
  author-side path `--write-report` refuses to write when any check fails and
  the pytest harness cannot reach it — `runpy.run_path` executes the module
  body, never the `__main__` block) and byte-pinned to a live devices-suite
  run by `tests/contracts/test_architecture.py::test_validation_report_matches_live_run`
  (sorted rendering, so the pinned bytes are a function of the check set only,
  not platform glob order; three tamper cases prove the comparison detects a
  flipped line, a reordered check list, and a bumped headline, and the
  `docs/README.md` row is tied to
  the headline count). Superseded versions' reports are frozen historical
  evidence, never regenerated. *A hand-transcribed count beside the corpus it
  claims to verify is an assertion; before the pin, in-place edits to the
  report landed gate-free (tier-2 prose is not digest-pinned by design —
  exactly the hole for a report that carries a measured count). The pin does
  not catch in-prose numbers ("Twelve class profiles", "fifty … contracts")
  drifting while the check lines stay right — that residual is deferred and
  review-guarded.*

  *Amendment (#102 D1):* the machine-written report family now covers the
  four standards suites — OTDP (`check_devices.py`), registry, execution,
  interface — and the closure docs-surface report
  (`docs/acceptance/validation-report.md` via `check_closure.py`). Each is
  written only by its own validator's `--write-report` epilogue (the shared
  module `scripts/architecture/_validation_report.py`; refuses on any
  failing check; structurally unreachable from the `runpy` harness — the
  argv gate sits in each script's `__main__` block, and `runpy.run_path`
  executes the module body with `__name__ == "<run_path>"`, so the harness
  never enters it. Residual: the shared MODULE is directly callable — the
  refuse pin itself calls `main()` — and refuse-on-red is the guard on
  that path) and byte-pinned to a
  live sorted render by the parametrized
  `test_validation_report_matches_live_run` and tamper arms. In-prose counts
  are now DERIVED from the values the suite computes (f-strings over
  `len(profile_map)`/`len(covered)`, the named schema tuples, `len(vec)`,
  the closure scenario-count variables) — the residual disclosed above is
  closed. Check names must stay path-portable (no absolute tree roots —
  `test_check_names_are_path_portable` anchors it), because sorted-render
  byte equality is only sound over host-independent names.
  `standards/plugin-ui/*/validation-report.md` are train evidence records,
  not suite renderings, and stay hand-committed historical evidence by
  design (issue #102 D1 design record §10: no checks-list substrate, the
  substance is not recomputable, and the live claims are already pinned by
  the pytest suites in gates).

- **[CON-12]** The compatibility-matrix render is a pure function of committed
  state — no remote URL, no submodule init or working-tree state enters it;
  the manifest's `sdk_compatibility` mirror equals the `compatibility` block
  of the SDK lock at the pinned gitlink commit — enforced wherever the
  submodule working tree sits at that pin (CI both lanes); a working tree
  away from the pin is refused by name before any comparison, never mirrored
  from — and the render fails closed rather than degrading when a committed
  source is absent — `src/benchweave/standards/matrix.py` `render_matrix` (rows from
  the standards manifest, SDK version/range/notes from the mirrored
  `sdk_compatibility` block, Sources from `pyproject.toml`
  `[project.urls] Repository` and the committed `.gitmodules`), the mirror
  comparison in `src/benchweave/standards/check.py` `run_check`
  (`sdk_compatibility_drift`), pinned by `tests/standards/test_matrix.py`
  and `tests/standards/test_check.py`. *A staleness gate that renders
  working-tree or remote state reds on correct committed files and teaches
  its readers to ignore it or "fix" it by committing checkout-state bytes
  (issue #158: a fork's `matrix --check` failed on a correct file, fork
  regeneration poisoned the Sources cells, and a moved submodule working
  tree reds the maintainer's own clone).*

  *Amendment (2026-09-24, issue #187 class closure): the lock's
  `compatibility.sdk` is itself anchored — it must equal the pinned SDK's
  own `pyproject.toml` version. Amendment (2026-09-25, in-fold mechanism
  upgrade): the version is read from the PINNED COMMIT's bytes via git
  (`git show <gitlink>:pyproject.toml` through the submodule's object
  store), never the working tree — the original wording trusted the pin's
  working-tree content and carried a disclosed dirt-at-pin residual (D5);
  both review lanes observed a dirt-at-pin false verdict, firing D5's own
  revisit trigger, and the mechanism closed it: a dirty checkout can
  neither false-red a healthy pairing nor false-green the both-sides-stale
  defect. Roots recording no gitlink read the working tree (no pin exists
  to diverge from). Refused by name when the pinned bytes are unreadable
  or the field undeclared (`sdk_version_unanchored`); the render's purity
  clause is unchanged — `render_matrix` still never reads the SDK's
  pyproject. The authority chain is pyproject@pin → lock → mirror.*
  Amendment (2026-09-26, issue #215, parent #203): the matrix renders one row
  per retained version from the policy block and promotion records; the purity clause (committed
  state only, no checkout/remote reads) is unchanged and extends to the new inputs.
  This amendment lands with slice 5 and becomes true then (CON-14's disclosure
  style) — the slice-1 mechanism mirrors the policy block; it does not yet
  render per-version rows.
  Amendment (2026-09-28, issue #219 — slice 5 LANDED): the per-version table
  is true now. `render_matrix` renders one row per retained version —
  stage (naming a recorded promotion where the promotion records carry
  one), range membership, yank with the derived move-to, and the
  from-predecessor migration-note pointer — from the policy block and
  the promotion records, and every render input (the two manifests, the
  promotion records, `pyproject.toml`, `.gitmodules`) is read from the
  commit HEAD records through a temp committed-view staging, falling
  back to the working tree only where the root carries no committed
  copy to diverge from (the `check.py` pyproject@pin dual posture), so
  an uncommitted edit moves no rendered byte — pinned by E3's
  working-tree-only-edit control. The SM-5 gate
  (`benchweave.standards.migration_notes`, suite-run like the train
  window and self-anchored on its own arrival the same way) refuses a
  post-adoption MINOR-or-greater bump whose from-predecessor note row is
  absent (`migration_note_missing:`) or whose pointer does not resolve
  to a file under the root (`migration_note_unresolved:`); the note
  carrier is the policy block's per-version row, and pre-adoption
  releases carry none by design (D6).
  Fold-wave correction (2026-09-28, #219 refute FIX B/F4): the committed
  read's fallback breadth is narrower than first written, and now stated
  exactly — wherever HEAD verifies, a path it does not carry is
  COMMITTED-ABSENT (required inputs refuse; the optional promotion-records
  input skips staging), never a working-tree read; the working tree is read
  only where no committed copy can exist to diverge from (a non-git root,
  or a repository with an unborn HEAD); a repository that exists but cannot
  be read refuses `matrix_committed_state_unreadable:` rather than
  substituting working-tree bytes. The git invocations scrub GIT_*
  environment variables, so a caller's environment cannot redirect the
  committed read. Pinned by the untracked-promotion-record and
  poisoned-GIT_DIR repros (`tests/standards/test_matrix.py`).

- **[CON-13]** Website version stamps are a pure function of committed state —
  claim sites in `website/index.html` carry `{{stg-*}}` tokens and never
  three-component version literals (T2 refuses `\d+\.\d+\.\d+` over the
  class-11 source set, the `website/` tree plus `index.qmd`; residual:
  two-component prose claims, issue #188 design deferral 5);
  `website_stamp_map` derives from the standards manifest's active versions
  and the `sdk_compatibility` mirror (CON-12's authority chain); substitution
  happens only in the assembly copy and `verify_tree` refuses any `{{`
  residue in any copied static-site file —
  `scripts/assemble_docs_site.py` `website_stamp_map`/`stamp_website`, pinned
  by `tests/contract/test_website_stamps.py`. The badge/href pair of a card
  carries one token twice, so a claim/link version disagreement is
  unrepresentable at the value level. *CON-12's #158 lesson applied to the
  public site (issue #188: hand-stamped versions sat on the site with every
  gate green — the CON-8 defect class on the one un-mechanised version-bearing
  surface; a stamp that read checkout or remote state would red on correct
  committed bytes).*
  Amendment (2026-10-02, issue #224, parent #209; rewritten to the pivot the
  same day): the plugin catalogue is generated and served from the registry
  repository; the gateway website carries no registry-derived bytes. The
  catalogue page is a deploy-time artifact of the registry repository's own
  Pages pipeline (a deploy of commit X serves X's catalogue by construction,
  with the generating commit stamped on the page), so there is no committed
  page, no gateway mirror, no pin and no generated panel block to drift —
  the entire cross-repo sync apparatus this amendment first drafted is
  deleted, not delegated. The gateway's plugins panel is a static teaser —
  timeless prose plus one outbound link, string-pinned, zero
  catalogue-derived data (no counts, no names, no versions) — pinned by
  `tests/contract/test_website_plugins_teaser.py`. With no mirror there is
  nothing to exempt: the class-11 literal scan returns to zero exemptions
  (its pre-slice shape), and `tests/standards/test_zero_literal_gate.py`
  returns to main's bytes.

- **[CON-14]** Dependency resolution is a pure function of committed bytes plus
  authored constraints; locks are canonical-JSON and byte-identical on
  re-resolution; single-standard upgrade moves exactly one row; pre-releases
  never auto-select; dev pins are content-addressed (git sha + per-file
  digests), opt-in per plugin, and never resolve from a wheel; retired
  identifiers never resolve; cross-standard constraint rows are committed
  side-table data enforced pairwise at bench admission —
  `src/benchweave/standards/` (the dependency-policy block and its loader,
  issue #215, parent #203; the resolver lands with slice 2 and makes these clauses
  true). *The registry lock-writer precedent (`registry/admission.py`
  `_lock_document`) is the shape; resolution must never depend on network,
  working-tree state, or an LLM in the control path (A04).*
  Amendment (2026-09-27, issue #216, parent #203 slice 2): the resolution
  clauses are TRUE as of this slice — `src/benchweave/standards/dependency.py`
  (intervals and caret expansion at the authoring boundary, the three-answer
  classification, minimal-motion resolution, the canonical lock v2 writer,
  `pin --locked`, and check's plugin dependency lane; `standards/cross-constraints.json`
  is the committed side table, enforced pairwise at resolve time). The dev
  clauses (content-addressed dev pins, wheel refusal) remain slice-4 future
  and become true there — CON-12's disclosure style.
  Recorded ruling (2026-09-26, VR-47 points 1–2 of the parent arc #203;
  landed by #215) — carried VERBATIM here and in `standards/GOVERNANCE.md`
  ("Recorded ruling — VR-47 points 1 and 2"), not paraphrased:

**R-1 (reopen, VR-47.1).** Issue #97's withdrawal of "range pins, a resolver,
lock formats, a mutable `-dev` stage, forward-compat tolerance" is superseded
in part. REOPENED: range pins, the resolver, lock formats, and multi-version
serving of retained versions — the out-of-tree breakage axis (a plugin
outside the tree cannot move in-arc with a bump) post-dates the #97 closure
and is new evidence. The `-dev` record's "Not in scope, ever" (issue #97, the
dev-stage row) is superseded for the serving/pinning question only, on the
same evidence, joining the earlier sanctioned reopen of the mutable `-dev`
stage (#168/#169). NOT reopened: cross-version tolerance (PR #59's rejection
stands — serving retained versions EXACTLY is the only tolerance; ranges
never fuzzy-match) and external standards indexes (the PRD's non-goal,
unchanged).

**R-2 (CON-10 amendment, VR-47.2).** CON-10 keeps what it protects — one
shared authority (the retained corpus and its manifests), one descriptor
dialect, one projection — and drops what it never needed: the singularity of
the served pointer. A descriptor validates against exactly one OTDP version
— its own pin — resolved from the retained corpus, digest-verified. PR #174's
rejection of version-matched schema resolution is superseded on both its
stated grounds together: multi-version serving answers the single-version-tree
ground (the manifest, export, sync and wheel now carry every served version),
and wheel-bundling of the served set answers the "structurally unbuildable"
SDK leg (the SDK validates offline against the pinned version's bundled
bytes; PRD VR-32, owner Q8). The one-entry-per-id manifest shape is
undisturbed; the equivalence census extends across the served set. CON-1's
#63 amendment and CON-8 each gain the dated amendments in
`docs/internal/invariants.md`. Nothing in PR #59 moves (VR-47.5):
per-plugin exactness relocates one global gate to N per-pin gates;
out-of-range stays non-conforming, unretained stays refused.

Amendment (2026-10-01, issue #288 M4 + LOWs 1/2, NIT-3): the move-to
derivation is ONE canonical pure function — `dependency.derive_move_to(row,
served, pin) -> MoveTo(version, downgrade, guidance_only)` — consumed by
every gateway surface (the resolver's yank warning and VR-37 field, the
admission classifier's yank note, the matrix yank cell) and
re-implemented SDK-side, pinned by twin tests asserting the same literal
expected strings in both repos. The warning formatters append
` (a downgrade — no served version is newer)` when the derived version
orders below the pin, and ` (guidance only — no version is served)` on the
empty-served fallback — design §3.3's "highest served non-yanked version
>= pin" rule is vacuous wherever its filter is nonempty (max(candidates
>= pin) IS max(served)) and is superseded by this annotation. Design
§3.5's removal-point sentence (deprecation warnings naming the range's
next lower bound after narrowing) is recorded as DISSOLVED by the landed
move-to posture (issue #288 LOW 1): naming the concrete move-to version
is strictly more actionable than naming where the range floor went.
LOW 2 annotation: the R-1/R-2 rulings above are carried verbatim in
`standards/GOVERNANCE.md` modulo line rewrapping and one phrase — this
copy says the dated amendments land "in `docs/internal/invariants.md`"
where GOVERNANCE's lift phrases the carrier as the invariants path from
the other side; both texts are frozen history and this note is the
disclosure, not an edit of either. NIT-3: the original CON-14 row above
carries no inline date on its face; this amendment carries its own
(2026-10-01) and names the omission rather than backfilling the row.
- **[CON-15]** Browser sessions are server-side, cookie-mapped,
  at-most-as-wide projections of a validated Identity — the cookie carries
  an opaque id only; scopes and expiry live server-side; narrowing is
  permitted and widening is structurally refused at the mint; logout,
  expiry and gateway restart invalidate server-side; the bearer token
  never reaches the browser — `src/benchweave/interfaces/sessions.py`.
  (2026-10-03, G2a, issue #303: anchored on the module contract of the new
  session store; first enforcement is the G2 design's login-code refusal
  matrix — the replay/expired/narrowing/restart acceptance arms.)
  **Amendment (2026-11-10, #625):** the validated Identity a session projects
  comes from a bearer token, and that token now has a shipped issuer —
  `benchweave token`, whose own obligations are CON-16. Before #625 the only
  issuer in the tree was documented as a test utility, so this row's premise
  ("a validated Identity") was reachable only by writing Python.


- **[CON-16]** An operator bearer token is minted from the data directory's
  signing secret and from nothing else, and that secret is never printed — the
  token is the only credential `benchweave token` emits, the secret stays on
  disk in `benchweave.env`, and it is read through the same bridge `serve` uses,
  so there is one reader of the file rather than two that can drift. The process
  environment wins over the file (set-if-not-set, as for `serve`) and that is
  disclosed as `secret_source` rather than left silent, because a stray exported
  secret mints a token the data-directory gateway rejects. The default scope is
  observe, so a default token reaches the read-only UI and nothing that mutates,
  leases or administers. The default lifetime STRICTLY exceeds the session
  ceiling, because `sessions.mint_login_code` refuses rather than clamps when
  `now + ttl > token.expires_at` — a ceiling-equal default would fail the
  no-flag `ui-login` path one second after minting — `src/benchweave/cli/commands.py`
  (`token`), `src/benchweave/cli/env_file.py` (`bridge_env_file`).
  (2026-11-10, issue #625: anchored on the printed-credential contract
  `setup --show-secret` already established, and on `identity.issue` as the one
  signer. First enforcement is `tests/cli/test_token.py` A1–A10; the arms that
  prove each claim can fail are A1's foreign-secret twin, A3's `--show-secret`
  positive control, and A5's short-token twin.)
  **Amendment (2026-11-10, #625 refute F4):** "never printed" is scoped to THIS
  command's own paths — stdout, stderr, `--json`, refusals and the traceback path —
  which A3 pins. It is not a claim about the credential-file loader: a corrupt file
  whose secret text lands in KEY position is echoed whole by the loader's existing
  `key name … does not match` refusal, in `serve` as well as here, and that refusal's
  wording is pinned verbatim by the twin suites in two repositories. Filed as its own
  defect rather than reworded here.


## Registry & plugin invariants

- **[REG-1]** A plugin is imported with no side effects, then explicitly opened with a
  scoped `HostServices` instance, then dispatched against with typed requests carrying
  monotonic deadlines — `src/benchweave/host/plugin.py` `DevicePlugin`. *A05: trusted
  plugins are still contained by lifecycle; import-time work escapes every gate that
  follows.*
  Amendment (2026-11-30, issue #228 slice 6, CR-43): published third-party packages
  execute only through the OTDP loader leg
  (`src/benchweave/registry/otdp_loading.py` `load_otdp_plugin` — bundle import fence
  and exec-time digest re-verification). The legacy cache loader
  (`src/benchweave/registry/activation.py` `load_plugin` — verified bytes, no import
  fence) refuses non-development lineage by named error
  (`legacy_leg_refuses_published`): the manifest's `registry_id` must be
  `dev-`-prefixed. The refusal is the last pre-execution gate, after the
  lineage-independent integrity family, so a tampered cache still reports
  `file_hash_mismatch` and nothing executes either way. It is execution posture, not
  admission semantics (CR-13 held, Q12). Pinned by
  `tests/integration/test_loader_parity.py`; the dev loop
  (`tests/integration/test_registry_dev_publish.py`) is the control arm.
- **[REG-2]** The timeout-after-dispatch rule: when a deadline passes, the plugin reports
  TIMEOUT with dispatch state DISPATCHED or UNKNOWN — never silently retries, and never
  claims `not_dispatched` for work already sent — `host/plugin.py`. *A06 made explicit:
  the ambiguity is preserved, not laundered into a clean answer.*
  Amendment (2026-09-19, issue #63, R1 from #66): dispatch-state honesty is a typing
  boundary too — `not_dispatched` is reserved for failures that precede any device
  evaluation, and an argument that violates its action's input typing (the profile
  catalog types the field) never reaches device evaluation: a wrong-typed argument can
  never yield `DEVICE_REJECTED`. A well-typed argument rejected against device state or
  envelope stays `DEVICE_REJECTED`/`dispatched`. Pinned by the sim_psu fault matrix
  (`write_wrong_type_invalid_framing`, `invoke_measure/output_nonstring_token_*`).
- **[REG-3]** Registry admission pins the complete dependency closure; publication and
  installation never authorize control (A11) — `src/benchweave/registry/admission.py`,
  pinned by `tests/contract/test_registry_admission.py`. *A downloaded package is data
  until commissioned locally; an install path that grants authority is the whole security
  model inverted.*
- **[REG-4]** The gateway's OTDP adapter mirror is pinned three-way in every CI run —
  expected literals ↔ the pinned SDK submodule's protocol
  (`packages/sdk/src/benchweave_sdk/interfaces.py`) ↔ gateway code
  (`src/benchweave/host/otdp_bridge.py`: `_Context`, the AST-extracted `self._adapter`
  call set, the enforced envelope key sets) ↔ the active corpus schema (`$defs`
  envelopes and the four vocabularies in `src/benchweave/host/types.py`) — by
  `tests/sdk/test_adapter_agreement.py`, whose documented gaps (the HostServices
  transport/evidence members, CaptureServices, dataset_id, the error
  `^x-` extension-key delta) carry their own presence assertions so silent narrowing
  becomes a visible diff. Structure only, not semantics: names, arity,
  keyword-only-ness, coroutine-ness, key/enum sets. *The hand-mirror is otherwise
  checked only at release smoke (the installed distribution), so protocol-shape drift
  between the two repos is invisible in CI until this pin.*

---

- **[REG-5]** Publishing-lane records are canonical, schema-validated JSON
  committed in the registry repository of record (benchweave-registry), the
  review block rides inside the origin-signed manifest (registry standard
  0.1.2; one signature attests release and review together), and the gateway
  never consults it — admission validates structure and verifies the four
  pillars and nothing else (CR-13 held, Q12); lane gates refuse dev-unsigned
  lineage (``dev_lineage_refused:``), mutable source refs
  (``source_ref_mutable:``), declaration-less submissions
  (``capability_declaration_absent:``) and closure-diff-less publish records
  (``closure_diff_absent:``) at packaging time, SDK-side; the records-validity
  gate (registry-repo CI) refuses changes-requested-without-failure (CR-10),
  findings-less reviews (CR-60), kind-less records (CR-56) and closure-digest
  disagreement (CR-38); every publish record's sign-off names the closure
  digest the release actually carries, and the signed manifest's review block
  pins the review record's own digest (the review-to-sign swap defense,
  CR-11/CR-14) — `benchweave-registry/scripts/validate_records.py` +
  `scripts/registry/sign_release.py`, pinned by the registry repo's validity
  suite and `tests/contract/test_sign_release.py`. *Disclosure clause (Q16):
  per-plugin isolation, the evidence MAC and the plugin-independent safe state
  are recorded residuals — the lane never claims them (NFR-S1); kind tags are
  machine-checked at write time from slice 1, with `community-shared` records
  activating in slice 5.*
- **[REG-5a]** *Amendment (2026-10-03, issue #225 slice 3):* the namespace/lifecycle
  clauses are true now — lifecycle records are per-op shape-enforced with ORDERING
  semantics (a yank record's cited `status_sequence` must not exceed the served status
  document's sequence and the served lifecycle must be `yanked`; a served `yanked`
  status requires its yank record; a stale yank record legitimately rides a newer
  status revision that preserves lifecycle `yanked` — ordering mirrors the resolver's
  high-water check, and re-yank is representable with multiplicity nothing consumes
  yet; an advisory record requires its advisory in the served status's `advisories[]`
  and a served advisory requires its record; an unlist record removes the catalogue
  row and touches no status document — the release stays admissible; a withdraw
  record is pre-acceptance only, and post-publication withdrawal is advisory or
  unlist); namespace assignment is restricted to vetted publishers under the
  committed similarity rule with delimiter-bounded containment (records-CI refuses
  unvetted publishers, collisions, reserved namespaces and reserved-plugin
  near-matches under the same predicate; vetting citations must resolve); transfer
  requires both consents naming the publishers plus a receiver vetting reference
  resolving to a vetted publisher held to the CR-35/39 bar — a transfer record
  without those is unrepresentable, though reassignment by abandonment remains
  possible (bounded by the namespace rules, not by transfer records), and transfer
  does NOT move release authority: publish-status/yank/advise authority is scoped to
  the origin key's holder plus PR review, and existing release paths are immutable
  history; no operation erases a signed release from history (append-only records;
  git history is the floor); lane authorities fail closed (records present without
  `lane-rules.json` or `publishers.json` refuse). *Held interim (issue #225 F2/F3):
  the origin root is not yet minted — served status documents carry no signature and
  the replay reports the typed interim until the maintainer ceremony lands; nothing
  repo-side binds a status signature to a root today.*
  Amendment (2026-10-02, issue #224 slice 2; rewritten to the pivot the
  same day): the clause "the generated index is never hand-edited on
  either side" now has one side — the registry repository, where the
  committed index stays pinned to regeneration from records by the
  `--check` (`index_drift:`) discipline and the catalogue page is a
  deploy-time artifact of that repository's Pages pipeline. The gateway
  mirror and its three gates (render guard, authority pin, registry-side
  `mirror_drift:` refusal) are deleted with the pivot — there is no second
  copy to keep honest. The generator's yank arm remains the single source
  of what the catalogue offers: a release whose status document carries
  `yanked` or `revoked` drops out of the index at regeneration (CR-25's
  "no stale rows survive a yank"), while the record and git history
  retain it.
- **[REG-5b]** *Amendment (2026-10-04, issue #226 slice 4):* the reach clause is true
  now — yank/advisory reach commissioned gateways through the run-build status
  consult with a stated, testable bound (NFR-S2's denominator) and cached cost
  (NFR-S3). `commissioned_device_closure` consults every closure release's
  status beside its manifest re-read: schema-loaded, signature-verified against
  the session's trust roots, release-bound, gate-checked on the consult clock
  (sequence FLOOR — same-sequence replay is the healthy re-consult) and
  lifecycle-checked; a published `revoked`/`yanked` refuses the next run-build
  (`closure_status_revoked` / `closure_status_yanked`), an advisory DELIVERS as
  an append-once operator record and never refuses the run, and the view is
  cached per session under `_STATUS_CONSULT_BOUND_NS` = 300 s
  (`device_closures.py`), measured at +4.63 ms median / +8.77 ms p95 per cold
  run-build on a 3-release closure (N = 20, this lane's machine, macOS arm64,
  Python 3.13) with zero origin reads inside the bound. The bound's
  denominator (PR #391 R5): it covers gateways REACHABLE at next run-build
  after publication — their refusal or advisory lands with delay at most the
  bound; gateways OFFLINE since publication or running no builds are covered
  by the recorded operator-delivery half instead, landing at their next
  consult whenever that happens, and until then the bound makes no claim
  about them. Two precision notes
  the seam needs: (a) ADMISSION still never consults `review` — byte-true,
  pinned by `tests/contract/test_registry_review_block.py`'s admission-
  indifference arms; the RUN-BUILD consult reads `review` for drift SURFACING
  only (`closure_status_approval_drift` records, run continues), never as
  provenance, never for gating; (b) the consult's verification posture is the
  session's fail-closed `required` policy over the status channel the origin
  actually serves — an origin routed without a trust root refuses
  `closure_status_root_absent` (degrade loudly, never silently skip
  verification), so reach is only as good as the origin's status channel
  (the registry repository's F2/F3 residual, #225). Pinned by
  `tests/integration/test_run_activation.py`'s D1–D4 family.
- **[REG-5c]** *Amendment (2026-11-30, issue #228 slice 6):* the
  execution-posture and trust-hardening clauses are true now. Every
  mechanism below is execution or provisioning posture; what admission
  verifies is unchanged (CR-13 held, Q12), and `registry/authenticity.py`
  — the verification code — is byte-unchanged by the slice.
  - *Sim-lane separation (CR-44).* `interfaces/app.py:_load_sim_plugin`
    resolves only the fixed in-tree fixture map; an unregistered name
    refuses `sim_fixture_unregistered` before any path is built or any
    import runs, so a registry package's module, another in-tree plugin,
    or a case or path variant of a registered name cannot ride the lane.
    What the guard does not catch: a registered name whose in-tree file is
    replaced (that is the signed-fixture and name-screen domain). Pinned by
    `tests/unit/test_sim_lane_guard.py`.
  - *Isolated evaluation (CR-46).* `trial.run_untrusted_trial` verifies the
    EFFECTIVE isolation posture at launch — unprivileged identity,
    read-only code root, writable-and-executable memory refused — and
    refuses `trial_isolation_missing`, naming every absent marker, before
    any plugin code runs. No parameter asserts a posture: the gate is
    probed, never declared. Pinned by `tests/unit/test_trial_isolation.py`.
  - *Egress decision (CR-47).* `deploy/PERMISSIONS-REVIEW.md` §8 records
    plugin-originated outbound connections as an ACCEPTED risk until
    legitimate endpoints are nameable; operator deploy configuration owns
    the allowlist (Q18) and the CR-45 publisher declaration is the
    discovery input. The address-family fence bounds bind surfaces, not
    outbound connections; that rationale is withdrawn. Pinned by
    `tests/cli/test_deploy_egress_decision.py`.
  - *Protective-path responsiveness (CR-48).*
    `qualification.qualify_protective_responsiveness` measures dispatch
    and verify latency under a documented load against the commissioned
    budget and records `pass` only when every sample of both legs returned
    inside its budget with status `ok`; a dispatch that does not return is
    recorded as unreturned and never given a figure.
    `validate_qualification_record` refuses a `pass` without the
    `protective_responsiveness` block, with a malformed one, or against a
    failing measurement (`responsiveness_absent`, `responsiveness_invalid`,
    `responsiveness_lying_pass`). The bridge cannot interrupt a blocking
    adapter, so this evidence is the publishable control. Pinned by
    `tests/integration/test_qualification_responsiveness.py`.
  - *Trust-root provisioning (CR-40, CR-41).* With an independently
    provisioned verifier (`BENCHWEAVE_TRUST_VERIFIER`),
    `registry/trust.provision_trust_root` trusts the origin root only after
    the signed fingerprint list (`<registry>/trust-roots.json` and its
    detached signature) verifies against that verifier, is not older than
    the recorded floor, and names the root's fingerprint `active`. Eleven
    named reasons keep a verification failure distinct from a missing, an
    ambiguous and an inactive key, and keep an unreadable floor distinct
    from an unpersistable one. One authenticated list update retires,
    rotates or revokes a key across every release it signed; no release is
    republished. The floor is the higher of the operator-recorded cutover
    (`BENCHWEAVE_TRUST_MINIMUM_SEQUENCE`) and the highest sequence this
    gateway provisioned (`<work_root>/trust-metadata-floor.json`; a
    malformed file refuses). With no verifier provisioned the root loads as
    it sits — the staged cutover's interim posture; requiring the policy in
    production is the operator's cutover. Pinned by
    `tests/contract/test_trust_root_provisioning.py` and
    `tests/cli/test_trust_provisioning_env.py`.
  - *Production origin posture (Q17).* `Resolver(origins,
    production=True)` refuses to hold a `dev-unsigned` origin
    (`dev_origin_refused_in_production`) — one structural fence at the
    constructor and no resolve-time re-check, since an origin that cannot
    enter the map cannot be routed. `BENCHWEAVE_ENV=production` arms it at
    the entry point; the default posture is development and the documented
    dev loop is unchanged. Pinned by
    `tests/contract/test_production_dev_origin_refusal.py`.
  *Held residuals (Q16, unchanged):* per-plugin isolation, the
  tamper-evident evidence MAC and the plugin-independent safe state are
  recorded structural needs, not shipped; the trial gate bounds the blast
  radius of untrusted execution under the deployed unit's hardening and is
  neither a sandbox nor a VM boundary (NFR-S1). The trust-metadata floor is
  gateway-local state (the CR-55 class): a local writer can lower it, and
  the recorded cutover is the anchor that writer cannot move.
  *Open cross-repository, not closed here:* the registry repository
  publishes no fingerprint list at this revision — the list format above is
  the gateway's consumer contract awaiting ratification there — and its
  records schema carries no responsiveness field (design record §6, D11).

## Known open wounds

Some invariants sit next to known-imperfect code. Track the individual issue in the repo
tracker and cite it in review rather than building a consolidated weakness list here — a
one-stop map is more useful to an attacker than to a reviewer, who is only ever looking at
one diff. If a PR touches a wound, fix it or at least do not widen it, and say which.
