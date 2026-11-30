# Issue #613: the four gates-outcome divergences — measurement and causal record (ADR 0613 tasks 2 to 4)

author: Stephen Eaton

**Verdict, up front.** These are four separate defects, not one starvation
mechanism. Each row's CI signature was reproduced on a quiet machine by one
controlled change at its own boundary, with no load added at all, and none of
the four interventions touches a boundary another row depends on. CPU load is
the trigger that widens each window, not the cause. The natural reproduction
under load differs by venue and row: 2 of 30 for the evidence-gap row on the
Linux VM, 1 of 30 for the UI abort row on the macOS host, 0 of 30 everywhere
else. Four defects, four repair scopes; one row's repair is a runtime
supervision change and is escalated for review rather than made.

The contract of record is `docs/adr/0613-gates-outcome-divergence.md`. Where
this record and the ADR disagree, the ADR wins; nothing here disagrees with it.

## 1. What ran

### Venues and images (what actually ran, not what was wanted)

| Venue | OS and image | CPU capacity | Python | Workers |
|---|---|---|---|---|
| macOS host | macOS 26.6.2 (Darwin 25.6.0), arm64, Apple M1 Max. Bare host, no container image. | 10 logical CPUs | 3.13.13, uv 0.12.12 | 1 |
| Linux VM | Debian GNU/Linux 12 (bookworm) container `ghcr.io/astral-sh/uv:python3.13-bookworm@sha256:cbea2305af8b98492add6e0e3ef77bee15a156d00fc6e47c4b890a91f25608d9`, on a local podman machine VM: Fedora CoreOS 44, kernel 7.1.3-200.fc44.aarch64, 5 vCPU, 10.7 GiB | 5 vCPU (cgroup quota 500000/100000) | 3.13.11, uv 0.9.30 (image), sqlite 3.40.1 | 1 |

**This is not CI.** The CI venue is `ubuntu-latest`, x86_64, Python 3.13.18
under uv (read from the CI logs). Nothing here ran on it. The Linux VM is
aarch64 on a laptop-class hypervisor; its scheduler, storage latency and
process timing are its own. Every conclusion below is labelled with the venue
it came from. The CI-equivalent x86_64 measurement is a gap, stated again in
section 8.

One machine was not quiet. Other work on the macOS host kept its 1-minute load
average between 38 and 128 (median 93) on 10 CPUs for the whole run; its
"baseline" means no load added by this experiment, not an idle host, and its
baseline-versus-loaded contrast is weak for that reason. The Linux VM's
baseline was quiet (its load average reading of 0.02 to 4.8 is the trailing
average of the previous block's generators decaying, since blocks interleave).

### Harness, selection, load

- **Selection (baseline venue, the ADR's isolated test).** One row per
  invocation, one worker, through the existing gates entry point with the
  locked environment: `uv run python scripts/gate.py --fast --only pytest
  <row>`, which runs `uv run pytest --junitxml=... <row> -m "not browser"`.
  The verdict is the gate's exit code and its junitxml, never a summary line.
- **Load profile.** Baseline: one worker, zero generators. Loaded: the same
  worker plus one single-threaded deterministic busy process per effective CPU
  (10 on macOS, 5 in the VM), 100% duty cycle, count cap 16, per-generator
  wall-clock ceiling 180 s as a backstop to the stop file (every block ended
  at the stop file), 2 s warm-up before the block's first execution. Blocks
  interleave: all four rows once baseline, then all four rows once loaded.
- **Records.** `scripts/investigations/613/` (seven files; see the census
  commit note). `bw613_probe.py` is a pytest plugin loaded through
  `PYTEST_PLUGINS`; the four tests under measurement are the originals and
  were never edited. Each record carries log lines, call timings, post-hoc
  reads of the databases and supervision files the test left, pytest's own
  captured output, and the row's boundary observations. `bw613_trace.py`
  traces the lifecycle row's daemon and stop CLIs across processes.
- **Integrity.** 480 executions, one record per execution, zero infrastructure
  errors and zero phase errors in both venues. The tracked tree at measurement
  time is identical to `origin/main` 8a3b5d05 over the measured paths (src,
  tests, fixtures, standards, scripts/gate.py, pyproject.toml, uv.lock); the
  SDK pin is e99965e (v0.24.0); the lockfile digest
  `f86bf953643f442f684b77ea75f138849ab5401cb54b23b158ac2da9144c0202`
  (revision 5) is the same in both venues.

### Which commit each run executed at, and where it lives now

A record names the commit it ran at. The branch was rebuilt on `main` before
this pull request (the scripts census moved in the same commit as the tree
change, per its own ratchet note), so those ids are not on the branch. The
harness files are content-identical in both directions, verified by diff, and
every record carries the sha256 of each harness file.

| Run set | Executed at | Identical content on the branch |
|---|---|---|
| Isolated measurement, both venues (480 records) | `b606c76f` | `592746b9` — same `scripts/investigations/613` tree (git tree `fb5c1221`) |
| Causal probes (both venues) | `4b2cc6b9` | harness files identical to `0c5bae19` except `measure.py`, which differs only by the later sanitizer, gates-venue classifier and ceiling changes (record text sanitization is one of them; the evidence tree was re-sanitized with the final version) |
| Task-3 checks, first gates replays | `8b614eb0` (task 3), `acbdadaa` (replays) | `0c5bae19` harness tree (git tree `6b0c0363`); the ceiling fix is `f430a160` |

At the rebuilt commits the four row test files are `tests/cli/test_lifecycle.py`
7cac856e, `tests/integration/test_run_activation.py` a7f90ab7 and
`tests/integration/test_event_recovery.py` b194ee84, byte-identical to the
measured ones; `tests/interfaces_ui/test_ui_stream.py` is 4436f034 (measured)
and d06b32ff (task 3's diagnostic only: 13 insertions, 3 deletions).

## 2. Results of the isolated measurement

Per-condition counts, with failures, phase errors and infrastructure errors
separate. A failure rate's bound is the one-sided exact 95% upper bound on the
probability of failure per execution; 0 of 30 is an observation with a
denominator, not a zero rate. Test time is the junit testcase's own.

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| 1 evidence gap | macOS baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 0.84 / 1.33 / 1.49 |
| 1 evidence gap | macOS loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 1.19 / 1.64 / 1.79 |
| 1 evidence gap | Linux baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 0.97 / 1.73 / 1.86 |
| 1 evidence gap | Linux loaded | 30 | 28 | 2 | 0 | 0 | 2/30 (≤ 19.5%) | 1.42 / 3.55 / 3.91 |
| 2 R15 | macOS baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 0.57 / 0.91 / 1.07 |
| 2 R15 | macOS loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 0.77 / 1.21 / 1.27 |
| 2 R15 | Linux baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 0.63 / 1.26 / 1.43 |
| 2 R15 | Linux loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 0.95 / 2.26 / 2.32 |
| 3 concurrent stops | macOS baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 4.22 / 6.40 / 6.43 |
| 3 concurrent stops | macOS loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 3.45 / 7.64 / 7.73 |
| 3 concurrent stops | Linux baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 2.39 / 8.95 / 8.96 |
| 3 concurrent stops | Linux loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 3.14 / 9.81 / 13.31 |
| 4 UI abort | macOS baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 1.01 / 1.13 / 1.28 |
| 4 UI abort | macOS loaded | 30 | 29 | 1 | 0 | 0 | 1/30 (≤ 14.9%) | 1.27 / 1.94 / 6.16 |
| 4 UI abort | Linux baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 1.12 / 1.32 / 1.37 |
| 4 UI abort | Linux loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (≤ 9.5%) | 1.30 / 2.22 / 2.41 |

The three failures carry the CI signatures exactly in text (the file:line
differs only because the test files moved between those commits: the CI-era
row-1 line was 835, it is 851 at the measured commit; row 4 is 278 in both):

- `linuxvm-l-r1-0002` and `linuxvm-l-r1-0004` (Linux loaded): `test_event_recovery.py:851 AssertionError: exactly one evidence_gap, got []` — the CI attempt-1 signature (line 835 in that era's tree).
- `macoshost-l-r4-0019` (macOS loaded): `test_ui_stream.py:278 AssertionError: abort did not tear the bridge down` — the #605 row-4 signature.

### Boundary observations (measured here, by the probe)

**Row 1 — the gap is published after the terminal state is visible.**
Retention was never the problem: every one of the 120 executions of this row
(60 per venue) reached and exceeded the quota (first rejection at retention
attempt 11 in all 120; 30 to 34 attempts, 20 to 24 rejections recorded) and
appended its `evidence_gap`, matching the CI attempt-1 log line
(`evidence_gap run_id=run-5841ebb7376c4bbf retention_failures=24`, read from
job 127797277312). The ordering is the whole story: the worker commits the
terminal queue state first and appends the drain-side bench events after
(`worker.py`: `put_run_state(terminal)` then `_emit_completion`), and the test
treats terminal visibility as "the gap is observable".

- gap appended after the terminal projection (ms): macOS baseline median 0.5,
  max 5.6; macOS loaded median 0.4, max 5.5; Linux baseline median 1.6,
  max 37.6; **Linux loaded median 10.0, max 127.7**.
- the test's first observation of terminal came after the gap in 117 of the 120
  executions (margin 7.5 to 206 ms). In the other three — all Linux loaded —
  it came before: two failed with the CI signature (the gap landed 45.7 ms and
  17.0 ms after terminal visibility, and 43 ms and 11.5 ms after the test's
  last bench-stream read), and one passed only because its third read still
  saw the gap (the gap landed 26.0 ms after visibility but 127.7 ms after the
  projection).

**Row 2 — one over-budget read poisons the bridge.** The R15 lattice reads its
signal at a 50 ms poll budget (`bench_poll_ns`, from `poll_ms: 50`). Adapter
dispatch latency: macOS loaded maximum 23.9 ms; Linux loaded maximum 11.2 ms.
No execution overran, none poisoned. The single `stream_subscribe_refused`
warning was present in all 120 executions of this row and no other warning or
error line appeared — matching the CI attempt-2 captured log, which contained
only that line.

**Row 3 — the two stop CLIs' post-exit hold probes run within microseconds of
each other.** Both permitted orders occur naturally (first verdict refused/
plain in 55 of the 120 executions of this row, accepted/protective in 65).
When the two CLIs are both alive at the daemon's exit, their post-exit
`daemon_holds()` probes came as close as 2 µs (macOS loaded) and 12 µs (Linux
baseline), while one probe's call took 46 to 3618 µs. No false `held` occurred
in any of the 120; the intervention shows it takes only the call overlapping
the other's lock hold.

**Row 4 — the release depends on generator finalization.** Client abort to
deregistration (ms): macOS baseline median 1.25, max 7.2; macOS loaded median
4.0, p95 82.2, **max 5100.8 (the failure)**; Linux baseline median 0.6, max
3.6; Linux loaded median 1.1, max 68.1. The failing trial's timeline: client
abort at 922.8, server connection lost at 927.5, Starlette delivered the
disconnect at 954.5, the generator ran one more poll at 957.2, the stream task
ended with `CancelledError` at 960.9 **without entering the generator**, and
the deregistration landed at 6023.7 — server teardown. No generation-1 or
generation-2 collection ran between 296 ms and the teardown.

## 3. Task 3: the timeout diagnostic (its own commit)

`tests/interfaces_ui/test_ui_stream.py::test_abort_deregisters_and_the_pair_starts_clean`
kept its 20 ms poll, its 5 s synchronisation budget and its same-pair reconnect
assertion. On expiry the assertion now reports the last result of
`bridge_benches` for the test session. Checked with a deliberately held fixture
bridge (the first deregistration skipped by the probe):

- before (the original test): `AssertionError: abort did not tear the bridge down` plus the assert introspection;
- after (the changed test): `AssertionError: abort did not tear the bridge down: after the 5 s synchronisation budget the registry still reported bridges on ['sim-bench'] for the test session (its last bridge_benches result)`.

Normal reconnect checked: the module passes through the gates entry point
(junitxml 12 tests, 0 failures, 0 errors, exit 0). The file's collected count
is unchanged (`win_core_manifest.py --check` exit 0). The measurement ran the
original test; the task-3 version runs only in the fallback venue and the
probes, and those two sets are kept separate in the records.

## 4. Causal probes (ADR task 4)

One intervention per probe, one boundary, no load added; the controls are the
same rows without the intervention (30 baseline and 30 loaded executions per
row per venue, section 2). Each probe ran 3 times per venue unless noted.
`bw613_intervene.py` (pytest process) and `bw613_trace.py` (child processes)
hold the interventions.

| Probe | Intervention | macOS | Linux VM | Signature produced |
|---|---|---|---|---|
| P1 | run worker stalls 400 ms before its first bench-stream append after the terminal projection | 3/3 failed | 3/3 failed | `test_event_recovery.py:851 exactly one evidence_gap, got []` |
| P2 | one adapter read takes 80 ms (cut at its 50 ms budget) | 3/3 failed | 3/3 failed | `test_run_activation.py:1353 'outcome_unknown' == 'passed'` |
| P3a | the real `daemon_holds()` probe's critical section stretched 250 ms, natural race | 6 runs: 4 with both CLIs alive at exit, 4/4 false `hold_desync`; test failed 1/4 | 6 runs: 5 with both alive, 5/5 false `hold_desync`; test failed 2/5 | `test_lifecycle.py:897 the plain refusal must be the typed run-active one` when the plain CLI is the victim |
| P3b | protective CLI starts 1.5 s late (plain-first order) | 3/3 passed | 3/3 passed | none: `stop_refused_run_active` then protective stop, as the test allows |
| P3c | plain CLI starts 1.5 s late (after the gateway is gone) | 3/3 failed | 3/3 failed | `test_lifecycle.py:894 stopped: True` vs `stopped: False / not_running` |
| P4 | the stream's first keep-alive held inside `await send(...)` until the client aborts | 3/3 failed | 3/3 failed | `test_ui_stream.py:278/283 abort did not tear the bridge down` |
| P4h | first bridge deregistration skipped (held fixture bridge) | 3/3 failed | 3/3 failed | the same, with the task-3 diagnostic naming `['sim-bench']` |

### Per-row mechanisms, dispositions and next repair scope

**Row 1 — explained.** The drain-side `evidence_gap` is appended after the
terminal queue state is committed, and the test reads the bench stream as soon
as terminal is visible. A stall of the worker between those two commits (the
scheduler can do this; P1 does it deliberately) produces the CI signature on a
quiet machine. The quota path is healthy: reached at attempt 11 in every
execution, gap appended in every execution.
*Next repair scope:* an ordering decision, not a timing one — either the
product publishes the drain-side bench events before the terminal projection
(or with it) so "terminal visible" implies "completion events durable", or the
test waits on the gap observable with a bounded wait instead of assuming the
order. No clock seam and no de-timing fix apply (it is not a wall-clock band).

**Row 2 — explained for the mechanism; the CI instance is consistent, not
proven.** One adapter read that overruns the monitor's 50 ms poll budget
returns `unknown`/`TIMEOUT` and poisons the bridge; every later dispatch is
refused (`INTERNAL_ERROR: A fresh opened bridge is required`), including the
safe transition's `disable` action, so `safe_state` is `unknown` and the run
ends `outcome_unknown` (body `tripped` on `dut-voltage-bounds: signal_invalid`).
The probe reproduces this 3 of 3 per venue with one change and no load. The CI
attempt-2 record's terminal reason is not recoverable: its log has only the
`stream_subscribe_refused` line, as every healthy execution does. Natural
latency stayed inside the budget here (worst 23.9 ms of 49.98 ms under load);
on a 4-vCPU CI runner with 4 xdist workers plus daemons, that margin is not
obviously safe.
*Next repair scope:* the run engine's read budget on a real clock (R15's
lattice uses `SystemClock` on purpose): either the monitor read gets a budget
that a loaded adapter cannot miss, or a late read that dispatched nothing must
not poison the session for the rest of the run. That is a design decision in
the control core; it is not a test-slack change.

**Row 3 — explained; repair is a runtime supervision change, escalated for
review and not made.** `daemon_holds()` takes the very lock it tests
(`flock(LOCK_EX|LOCK_NB)` then unlock). Two processes probing at the same
moment can therefore make one of them read "held" with the daemon long gone,
and `verify_gateway_identity` turns that into
`supervision_hold_desync: the daemon exited but the store hold is still held`.
P3a shows this fires in every run where both CLIs are alive at the exit (9 of
9 across both venues) once the real probe's critical section is stretched past
one poll period, and the daemon's own ordering is clean (`flock_released`
precedes `pidfile_removed` in every traced exit). The test then fails only
when the plain CLI is the victim (3 of 9); when the protective CLI is the
victim the test passes without noticing, because in that order it never
asserts the protective CLI's report — a second defect beside the first.
Two further truthful reports are unaccepted by the test: `stopped: False /
not_running` (P3c) and, when a late plain CLI overwrites an already-written
verdict and times out, `stop_timeout` after 15 s (seen on macOS only, 3 of 3;
Linux 3 of 3 passed — the boundary between those regimes is timing-dependent).
*Next repair scope:* runtime supervision — `daemon_holds` must not report a
concurrent prober as a holder (a non-taking probe, or a bounded retry that
distinguishes contention from ownership), and `lifecycle.stop`'s post-exit
check must not turn a contended probe into a desync. The test needs its
allowed-report set stated for the protective CLI as well. **This needs a
runtime supervision change; per the ADR it is escalated for review and I did
not change it.**

**Row 4 — explained.** When the disconnect's cancellation lands while the
stream task is inside `await send(...)` (the response body handoff through the
four `BaseHTTPMiddleware` layers the UI app stacks), Starlette's stream task
ends with `CancelledError` without resuming the generator, so
`_bridge_events`' `finally` — the deregistration — does not run. The release
then waits for async-generator finalization, which did not happen within the
budget (no collection; it ran at loop teardown). P4 reproduces this 3 of 3 per
venue by forcing that interleaving. The failing natural trial has exactly that
ordering (section 2).
*Next repair scope:* the UI gateway's stream route must make the bridge
release independent of generator finalization (close the body iterator
explicitly when the stream task is cancelled, or release on a done-callback).
Until then, a reloaded tab can get `409 conflict` on its own pair until the
stale bridge is collected. The 5 s budget stays a synchronisation budget;
task 3 gives it a usable failure message.

## 5. The shared-mechanism question

The issue asked whether "loaded-runner scheduling starving asynchronous
completion paths" explains all four. Tested three ways, all pointing the same
way:

1. **Load, as the only change, moves at most two rows.** Same harness, same
   rows, baseline versus loaded: rows 2 and 3 are 0 of 60 loaded executions
   each across both venues, and 0 of 60 baseline (upper bound 9.5% per
   30-execution cell). Row 1 moves only on Linux (2 of 30), row 4 only on the
   macOS host (1 of 30). If one shared starvation mechanism were the cause,
   one contrast would not be expected to move it in two different rows on two
   different venues.
2. **Each row fails without load.** P1, P2, P4 and P4h produce their CI
   signatures 3 of 3 per venue on a quiet machine by changing one thing at one
   row-specific boundary. P3a does the same for the lifecycle row's product
   signature (the false `hold_desync`) in 9 of 9 runs where its precondition
   holds. No intervention is a scheduling change shared with another row.
3. **No single repair follows.** The four next-repair scopes above live in
   four different places (worker ordering or test ordering; control-core read
   budget; runtime supervision; UI stream teardown). The ADR's rule for
   claiming a shared repair — one intervention that changes the outcome or
   lowers the failure rate in every row attributed to the mechanism — is not
   met by anything measured here.

What load does do is widen every window: it stretches the drain behind the
terminal state to 127.7 ms (row 1), consumes up to 23.9 ms of a 50 ms read
budget (row 2), brings the two hold probes within microseconds while
stretching their hold times (row 3), and delays the disconnect's cancellation
into the `send` handoff (row 4). Rows 1 and 4 share a pattern — an
asynchronous completion observed without an ordering guarantee — but they are
different code with different repairs. The rows are recorded as separate
defects.

## 6. ADR task 1 facts this record used

Task 1 is another worker's scope; these two facts were recovered while reading
the original signatures and are recorded here so the next pass does not
repeat the work:

- The CI attempt-1 signature (row 1) is in gates job **127797277312** of run
  42189358817 (2026-11-06T08:40:27Z to 08:44:40Z, failing step Test):
  `test_event_recovery.py:835 AssertionError: exactly one evidence_gap, got
  []`, with `evidence_gap run_id=run-5841ebb7376c4bbf retention_failures=24`
  in the captured log. The ADR/task-1 ledger had this attempt marked missing.
- The stop and UI rows' original signatures are in run **42577378935** (PR
  #609), job **129028031973**, recorded in issue #605: the UI row's `abort did
  not tear the bridge down` with `time.monotonic() 172.689384912 against the
  deadline 172.685827894`, and the stop row's plain CLI printing
  `Error: supervision_hold_desync: the daemon exited but the store hold is still
  held — verify no second process owns the bench` in place of a typed
  `stop_refused_run_active` refusal.

## 7. ADR fallback venue: CI's whole gates selection

The isolated test did not reproduce rows 2 and 3 in either venue, so the ADR's
fallback venue applies to them: the gates job's own parallel selection,
replayed as a separate venue in the Linux VM, with the probe loaded and the
worker count recorded. This venue runs the TASK-3 version of the UI test
(it is built on the same branch tip as the causal probes); the isolated
measurement above ran the original. The two sets are kept separate here and
in the records.

- **Selection:** CI's own test step — `gate.py --full`, the whole gates
  selection under pytest-xdist `-n auto -m "not timing and not browser"`,
  on 5 xdist workers (`gw0` to `gw4`, the worker markers the probe wrote in
  every worker).
- **Replays:** 3 baseline and 3 loaded, whole-selection wall time 200.0 to
  214.3 s (baseline) and 227.5 to 377.0 s (loaded). The first attempt at this
  venue, before the generator ceiling was sized to a whole replay, is not
  counted: its rows ran without the full load and were classed as
  infrastructure errors for exactly that reason.
- **Result: all four rows passed in all 6 replays (24 of 24).** Per replay the
  whole selection ran 4909 tests, 15 skipped, gate exit 1 (the selection is
  not green on this tree — see below). Row 1's ordering inside the parallel
  selection stayed comfortable: gap after terminal projection 1.2 to 9.0 ms,
  the test first observing terminal 7.6 to 137.3 ms after the gap, quota
  reached in every replay (34 attempts, 24 rejections).
- **The selection's own failures, beside the rows, never counted as theirs.**
  Five per replay are the venue's artifacts: `test_x5_unreadable_destination_
  refuses_typed`, `test_carry_b_unwritable_scratch_parent_refuses_truthfully`,
  `test_carry_b_unwritable_preexisting_scratch_dir_refuses_truthfully` and
  `test_sweep_over_unreadable_then_repaired_corpus_recovers_on_second_boot`
  are permission fixtures that do not refuse for the container's root user;
  `test_generated_conformance_test_compiles_and_runs` is a probe artifact: a
  nested pytest inherits `PYTEST_PLUGINS` and cannot import the probe module.
  One loaded replay (377 s) carried two more, neither one of the four rows:
  `tests/control/test_record_lane.py::TestFoldRow10SeamWorkerByteIdentity::test_refusal_strings_match`
  (`AdmissionRejected: corpus_pin_mismatch: standards/execution/0.1.0/
  bench.schema.json`) and
  `tests/integration/test_issue146_e2e.py::test_issue146_e2e_thirty_runs_
  through_the_real_activation_path` (`assert 'outcome_unknown' == 'passed'` at
  run 27 of 30 — the same outcome class as row 2, in a 30-run stress test
  under load). Both are recorded as adjacent observations, not findings of
  this investigation.

## 8. Limits and what is not here

- **CI-equivalent x86_64 was not measured.** The Linux VM is aarch64 on a
  laptop hypervisor. The CI run that produced rows 1 and 2 is the only
  x86_64 evidence that exists here; the natural rates on the real runner are
  unknown, and the intervals above are the best statement available.
- **30 executions per cell.** Zero-failure cells bound the failure
  probability at 9.5% (95%); they do not show the rate is zero.
- **The macOS venue was not quiet** (load average 38 to 128 from other work);
  its contrast is weak, as stated in section 1.
- **Probe overhead.** The instrumentation wraps product functions in-process
  (two clock reads and a list append per call) and a sitecustomize shim in the
  lifecycle row's child processes. No product file was changed for any of it.
  A probe defect is written into the record and never changes the test's
  result: three occurred while the harness was being built and probed (a
  missing event key, a wrong hook name, a parser that rejected a non-numeric
  value), each classed as an infrastructure error, never as a test result. No
  probe defect occurred in the 480 measurement executions.
- **Row 2's CI terminal reason** is not recoverable from its log (section 4).
- **Row 3's runtime repair is not made** (escalated), and the protective CLI's
  report is still unasserted in one order.
- The environment variable `PYTEST_PLUGINS` reaches nested pytest runs in the
  fallback venue: one unrelated test there (`tests/sdk/test_presentation_cli.py::
  test_generated_conformance_test_compiles_and_runs`) fails because a nested
  pytest cannot import the probe. It is a probe artifact of that venue, not a
  product or test defect, and it is listed with the replay's other failures.

## 9. Where the evidence is

`2026-11-30-issue613-evidence/` (index and `SHA256SUMS` in its README): one
line per execution under the evidence contract for all 480 isolated
executions and the fallback replays, the full records and pytest outputs of
every failure, representative full records for every probe, and the summariser
tables. The raw per-execution files (events, cross-process traces, post-hoc
reads) stay on the machine that ran them and are not committed;
`RUNS-DIGESTS.sha256` lists their digests. The failing executions' full
records and one representative full record per probe are committed.
