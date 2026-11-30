# 0613. Investigate divergent outcomes in the gates lane

- **Status:** Accepted
- **Issue:** #613
- **Decision:** Investigation and publication approved by the repository owner. A product repair requires evidence from the investigation.

## Context

Two attempts of CI run [42189358817](https://github.com/madeinoz67/benchweave/actions/runs/42189358817) on commit `13b450f0f4072db3fa34ac0d3cfead0de1da4284` failed at different assertions. Attempt 1 reported a missing evidence gap. Attempt 2 reported `outcome_unknown` in R15. The original stop and UI job IDs and effective runner capacity remain unknown. The current gates lane uses Ubuntu, a locked environment and parallel pytest (`.github/workflows/ci.yml:jobs.gates`).

## Decision

Compare matched baseline and loaded executions for each outcome. Start with 30 fresh executions per test per condition on a CI-equivalent Linux runner. Treat zero failures as an observation with a denominator and an uncertainty interval. Run a targeted ordering experiment wherever instrumentation identifies a plausible mechanism. A shared repair requires a controlled intervention that changes the outcome or lowers the measured failure rate in every row attributed to that mechanism. Record remaining rows separately as explained or unresolved.

## Options considered

| Option | Consequence |
|---|---|
| Fix presumed shared starvation | Small if the hypothesis is right. A shared timing change could mask evidence or alter real supervision behavior. |
| Investigate and repair each row independently | Limits the scope of each repair. Could duplicate work and miss a shared cause. |
| Matched measurements and targeted ordering probes | An upfront experiment costs runner time and supports a decision about which rows, if any, share a repair. Selected. |

## Evidence contract

Use one record per test execution with the test ID, Git SHA, SDK pin, run/job/attempt or unique local trial ID, OS and image, effective CPU capacity, Python and lockfile versions, test selection, worker count, load profile, elapsed time, failure signature and relevant boundary observations. Keep the checkout, fixtures, runner class and selection fixed within each comparison. Use one worker and no added load as baseline. For the loaded condition keep the worker count fixed and add repeatable CPU contention scaled to effective capacity. If the isolated test fails to reproduce, replay the gates job's parallel selection as a separate venue and record its actual worker count. Report per-condition failure counts, attempted counts and infrastructure errors separately. Keep timing and ordering observations in the investigation output. No runtime API, schema or configuration change is needed to collect this evidence.

| Test boundary | Observation and proving check |
|---|---|
| `tests/integration/test_event_recovery.py:test_evidence_storage_failure_emits_evidence_gap` | Trace retention attempts, quota rejection and publication relative to terminal visibility. Distinguish a quota never reached from a gap missing after a recorded rejection. Preserve the exact-one event, quota and evidence-reference assertions. |
| `tests/integration/test_run_activation.py:test_r15_fast_bench_signal_degrades_loudly` | Capture the refusal, any monitor or adapter failure and the terminal reason. Preserve the passed outcome, warning and absence of a live subscription. |
| `tests/cli/test_lifecycle.py:test_l11_two_concurrent_stops_one_action_truthful_reports` | Record request consumption, hold and pid observations, terminal outcome and both typed reports. Probe the permitted plain-first and protective-first orders using real supervision behavior. Preserve one protective action at most and both truthful reports. Escalate for review if runtime supervision needs a change. |
| `tests/interfaces_ui/test_ui_stream.py:test_abort_deregisters_and_the_pair_starts_clean` | At expiry report the last result of `src/benchweave/interfaces/sessions.py:bridge_benches` for the test session. Keep the 20 ms poll, five-second synchronization budget and subsequent same-pair reconnect assertion. A deliberately held fixture bridge should produce the diagnostic. |

## Tasks

1. Recover historical CI metadata and build the per-attempt ledger. Verify each located signature against its original logs. Mark missing provenance explicitly.
2. Measure the four rows with the evidence contract. Use the existing gates entry point and locked dependencies. Report comparable counts and the residual baseline rate for rows 1–3. Depends on task 1 for historic comparison.
3. Improve only the timeout diagnostic in `tests/interfaces_ui/test_ui_stream.py`. Check the delayed failure and the normal reconnect. This can proceed independently in a separate worktree. Use the original test in measurement before comparing baseline rates.
4. Run targeted causal probes and record the disposition and next repair scope per row. Depends on task 2. A shared change needs a before/after comparison with a control. An inconclusive experiment ends with an unresolved finding.

## Stability and rollback

Keep #605 timing bands, the #576 clock seam, the gates selection and existing product contracts in place. No new dependency or migration is needed. Revert the test-only diagnostic independently if needed. Keep measured evidence with the issue when an experiment or subsequent repair is reverted.

## Accepted repair addendum

**Status:** Accepted on 2026-12-01 by the repository owner (Orca item 212).

### Context

The investigation in [PR #694](https://github.com/madeinoz67/benchweave/pull/694) separated four mechanisms using matched baseline and loaded trials plus targeted probes. Its test-only UI timeout diagnostic has landed. The original R15 CI terminal reason remains unavailable, so the demonstrated mechanism is consistent with that failure and historical attribution remains unresolved. The CI-equivalent x86-64 measurement is tracked in #702 as a separate, non-gating follow-up.

### Decision and options

Land four independently reversible changes. Each has a targeted regression that fails before its corresponding repair and passes after it. Review protective recovery and supervision independently for operational safety before merging either change.

| Option | Consequence |
| --- | --- |
| Staged per-row repairs (selected) | Contains product changes to the demonstrated boundaries and allows independent verification and rollback. |
| Test-only stabilization | Removes the evidence test's ordering assumption and improves UI diagnostics, but leaves the protective recovery, supervision, and stream cleanup defects in the product. |
| One scheduler change | Would require a common causal intervention supported across the rows. The measurement found distinct mechanisms. |

### Contracts and implementation slices

1. **Evidence gap — test only.** In `tests/integration/test_event_recovery.py:test_evidence_storage_failure_emits_evidence_gap`, wait for the current run's gap event with a bounded observable wait. `src/benchweave/interfaces/worker.py:_drain_with` commits terminal state before `_emit_completion`; preserve that ordering. After the event is visible, retain the exact-one, quota and evidence-reference assertions. Prove the existing gap assertion fails when completion publication is held after terminal visibility, then verify the revised test passes on release and fails when the event is missing or duplicated.
2. **Protective recovery — control and OTDP host.** Scope to `src/benchweave/control/protection.py:read_signal_values`, the protective transition that consumes its result, `src/benchweave/host/otdp_bridge.py:OTDPBridge.dispatch`, and their regression tests. A late read stays invalid and a poisoned bridge stays unusable. Allow a bounded protective operation through a fresh bridge only after the prior operation is quiescent and exclusive device ownership is confirmed. Never replay the expired read. Report a safe state only after positive confirmation of the protective action. If quiescence, ownership, reopening or confirmation cannot be established within the existing safety constraints, retain the unknown state. Demonstrate both branches with a controlled late read and verify that protection still trips. If the runtime cannot prove quiescence and ownership, return that limitation for design review before changing behavior.
3. **Concurrent stops — supervision and CLI.** Scope to `src/benchweave/state/hold.py:daemon_holds`, `src/benchweave/supervision.py:verify_gateway_identity`, `src/benchweave/cli/lifecycle.py:stop` and the at-rest and lifecycle tests. Use a POSIX shared nonblocking observation compatible with other probes and incompatible with the gateway's exclusive hold. Preserve fail-closed unreadable-marker behavior, actual ownership rules, and Windows locking semantics. Check both callers' typed reports against request consumption, including a caller arriving after exit. A timeout or contradictory report stays observable and does not count as success. Force overlapping post-exit probes and prove they do not report false ownership. Repeat with a real holder, exercise both request orders and prove at most one protective action.
4. **UI disconnect — SSE response.** Scope to `src/benchweave/interfaces/ui_stream.py:register_stream_route`, `_bridge_events` and `tests/interfaces_ui/test_ui_stream.py`. Bind bridge release to the response lifetime with one cleanup owner. Cover normal completion, send failure, cancellation before the first yield, and cancellation while send is suspended. Cleanup for a prior connection must never release its replacement. Verify the same pair can reconnect within the existing five-second synchronization budget without garbage collection. Preserve the existing timeout diagnostic, wire format and refusal semantics.

Tasks 1, 3 and 4 can proceed in separate worktrees alongside task 2. Start with each task's own reproducer and keep commits independently revertible. For task 2, confirm the ownership and quiescence contract before implementation. For tasks 2 and 3, obtain independent safety review before merge.

### Stability and rollback

Preserve the existing timing bands, clock seam, gate selection, public API and storage formats. No new dependency or migration is required. Revert the individual repair and its regression together if necessary. Retain the investigation evidence and treat any inability to confirm a protective operation or establish exclusive ownership as an unresolved safety outcome.
