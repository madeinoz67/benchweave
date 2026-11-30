## Venue: macos-p1-row1-stall

Image: `bare host, no container image`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row1 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 1.036 / 1.063 / 1.063 |

- row1-baseline: 3 x `tests/integration/test_event_recovery.py:<n> AssertionError: exactly one evidence_gap, got []
assert 0 == 1
 +  where 0 = len([])`

**row1-baseline boundary observations:**

- retention_attempts: `{"max": 34, "median": 34, "min": 34, "n": 3, "p95": 34}`
- retention_rejections: `{"max": 24, "median": 24, "min": 24, "n": 3, "p95": 24}`
- executions_where_quota_never_reached: `0`
- executions_where_gap_was_appended: `3`
- gap_after_terminal_projection_ms: `{"max": 405.731, "median": 405.667, "min": 405.057, "n": 3, "p95": 405.731}`
- gap_after_terminal_first_visible_ms: `{"max": 248.075, "median": 246.562, "min": 244.804, "n": 3, "p95": 248.075}`
- test_reads_saw_gap: `{"False": 3}`
- first_bench_read_minus_gap_ms: `{"max": -242.753, "median": -244.589, "min": -245.861, "n": 3, "p95": -242.753}`

## Venue: macos-p2-row2-slow-read

Image: `bare host, no container image`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row2 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 2.295 / 2.306 / 2.306 |

- row2-baseline: 3 x `tests/integration/test_run_activation.py:<n> AssertionError: assert 'outcome_unknown' == 'passed'
  
  - passed
  + outcome_unknown`

**row2-baseline boundary observations:**

- dispatch_max_dur_ms: `{"max": 51.145, "median": 51.144, "min": 51.135, "n": 3, "p95": 51.145}`
- dispatch_median_dur_ms: `{"max": 0.015, "median": 0.014, "min": 0.012, "n": 3, "p95": 0.015}`
- dispatch_min_margin_ms: `{"max": 33.574, "median": 31.505, "min": 17.043, "n": 3, "p95": 33.574}`
- executions_with_over_budget_dispatch: `3`
- executions_with_poisoned_bridge: `3`
- protection_dur_ms: `{"max": 2006.09, "median": 2005.205, "min": 2002.569, "n": 3, "p95": 2006.09}`
- protection_safe_state: `{"unknown": 3}`
- terminal_outcomes_at_rest: `{"outcome_unknown": 3}`
- subscribe_refused_logged: `3`
- other_warning_log_lines: `{}`

## Venue: macos-p3a-row3-probe-stall

Image: `bare host, no container image`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row3 | baseline | 6 | 5 | 1 | 0 | 0 | 1/6 (upper bound 58.2%) | 2.276 / 6.035 / 6.035 |

- row3-baseline: 1 x `tests/cli/test_lifecycle.py:<n> AssertionError: the plain refusal must be the typed run-active one:
  Error: supervision_hold_desync: the daemon exited but the store hold is still held — verify no sec`

**row3-baseline boundary observations:**

- request_written_first: `{"plain": 2, "protective": 4}`
- first_verdict: `{"accepted/protective": 4, "refused/plain": 2}`
- plain_cli: `{"raised LifecycleError": 3, "returned stopped=True mode=protective note=True": 3}`
- protective_cli: `{"raised LifecycleError": 5, "returned stopped=True mode=protective note=False": 1}`
- identity_verdicts: `{"ours": 6}`
- post_exit_probe_gap_ms: `{"max": 7.717, "median": 0.864, "min": 0.0, "n": 4, "p95": 7.717}`
- max_probe_duration_us: `{"max": 255468.0, "median": 255357.0, "min": 252939.0, "n": 4, "p95": 255468.0}`
- post_exit_probe_margin_ms: `{"max": -247.643, "median": -253.339, "min": -255.354, "n": 4, "p95": -247.643}`
- executions_with_overlapping_post_exit_probes: `4`
- post_exit_probes_answered_held: `4`
- hold_desync_raised: `4`
- runs_body_outcome_at_rest: `{"cancelled": 4, "completed": 2}`

## Venue: macos-p3af-row3-forced

Image: `bare host, no container image`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row3 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 17.955 / 17.998 / 17.998 |

- row3-baseline: 3 x `tests/cli/test_lifecycle.py:<n> AssertionError: Error: stop_timeout: no verdict within 15s of the request (<tmp>/pytest-of-<user>/pytest-<n>/test_l11`

**row3-baseline boundary observations:**

- request_written_first: `{"protective": 3}`
- first_verdict: `{"accepted/protective": 3}`
- plain_cli: `{"raised LifecycleError": 3}`
- protective_cli: `{"returned stopped=True mode=protective note=False": 3}`
- identity_verdicts: `{"ours": 3}`
- post_exit_probe_gap_ms: `{}`
- max_probe_duration_us: `{"max": 252257.0, "median": 251813.0, "min": 251748.0, "n": 3, "p95": 252257.0}`
- post_exit_probe_margin_ms: `{}`
- executions_with_overlapping_post_exit_probes: `0`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 3}`

## Venue: macos-p3b-row3-protective-late

Image: `bare host, no container image`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row3 | baseline | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 3.412 / 3.523 / 3.523 |

**row3-baseline boundary observations:**

- request_written_first: `{"plain": 3}`
- first_verdict: `{"refused/plain": 3}`
- plain_cli: `{"raised LifecycleError": 3}`
- protective_cli: `{"returned stopped=True mode=protective note=False": 3}`
- identity_verdicts: `{"ours": 3}`
- post_exit_probe_gap_ms: `{}`
- max_probe_duration_us: `{"max": 254.0, "median": 215.0, "min": 162.0, "n": 3, "p95": 254.0}`
- post_exit_probe_margin_ms: `{}`
- executions_with_overlapping_post_exit_probes: `0`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 3}`

## Venue: macos-p3c-row3-plain-late

Image: `bare host, no container image`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row3 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 2.981 / 2.984 / 2.984 |

- row3-baseline: 3 x `tests/cli/test_lifecycle.py:<n> assert ('stopped: True' in 'stopped: False\nstatus: not_running\n' or '"stopped": true' in 'stopped: False\nstatus: not_running\n')`

**row3-baseline boundary observations:**

- request_written_first: `{"None": 3}`
- first_verdict: `{"accepted/protective": 3}`
- plain_cli: `{"returned stopped=False mode=None note=False": 3}`
- protective_cli: `{"returned stopped=True mode=protective note=False": 3}`
- identity_verdicts: `{"absent,ours": 3}`
- post_exit_probe_gap_ms: `{"max": 1096.99, "median": 1093.619, "min": 1088.811, "n": 3, "p95": 1096.99}`
- max_probe_duration_us: `{"max": 264.0, "median": 251.0, "min": 217.0, "n": 3, "p95": 264.0}`
- post_exit_probe_margin_ms: `{"max": 1096.739, "median": 1093.355, "min": 1088.594, "n": 3, "p95": 1096.739}`
- executions_with_overlapping_post_exit_probes: `0`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 3}`

## Venue: macos-p4-row4-send-hold

Image: `bare host, no container image`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row4 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 5.95 / 6.049 / 6.049 |

- row4-baseline: 3 x `tests/interfaces_ui/test_ui_stream.py:<n> AssertionError: abort did not tear the bridge down: after the 5 s synchronisation budget the registry still reported bridges on ['sim-bench'] for the test ses`

**row4-baseline boundary observations:**

- abort_to_deregister_ms: `{"max": 5061.269, "median": 5056.396, "min": 5046.757, "n": 3, "p95": 5061.269}`
- abort_to_server_connection_lost_ms: `{"max": 0.137, "median": 0.136, "min": 0.129, "n": 3, "p95": 0.137}`
- executions_deregistered_after_5s_budget: `3`
- last_bridge_benches_result: `{"['sim-bench']": 3}`
- reconnect_registers_refused: `0`

## Venue: macos-p4h-row4-bridge-held

Image: `bare host, no container image`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row4 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 5.929 / 5.969 / 5.969 |

- row4-baseline: 3 x `tests/interfaces_ui/test_ui_stream.py:<n> AssertionError: abort did not tear the bridge down: after the 5 s synchronisation budget the registry still reported bridges on ['sim-bench'] for the test ses`

**row4-baseline boundary observations:**

- abort_to_deregister_ms: `{"max": 1.028, "median": 0.68, "min": 0.626, "n": 3, "p95": 1.028}`
- abort_to_server_connection_lost_ms: `{"max": 0.352, "median": 0.134, "min": 0.125, "n": 3, "p95": 0.352}`
- executions_deregistered_after_5s_budget: `0`
- last_bridge_benches_result: `{"['sim-bench']": 3}`
- reconnect_registers_refused: `0`
