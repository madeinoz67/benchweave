## Venue: linux-p1-row1-stall

Image: `container (no image label available)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row1 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 1.115 / 1.257 / 1.257 |

- row1-baseline: 3 x `tests/integration/test_event_recovery.py:<n> AssertionError: exactly one evidence_gap, got []
assert 0 == 1
 +  where 0 = len([])`

**row1-baseline boundary observations:**

- retention_attempts: `{"max": 34, "median": 34, "min": 34, "n": 3, "p95": 34}`
- retention_rejections: `{"max": 24, "median": 24, "min": 24, "n": 3, "p95": 24}`
- executions_where_quota_never_reached: `0`
- executions_where_gap_was_appended: `3`
- gap_after_terminal_projection_ms: `{"max": 416.102, "median": 409.114, "min": 405.64, "n": 3, "p95": 416.102}`
- gap_after_terminal_first_visible_ms: `{"max": 360.271, "median": 315.334, "min": 281.237, "n": 3, "p95": 360.271}`
- test_reads_saw_gap: `{"False": 3}`
- first_bench_read_minus_gap_ms: `{"max": -279.59, "median": -313.46, "min": -358.402, "n": 3, "p95": -279.59}`

## Venue: linux-p2-row2-slow-read

Image: `container (no image label available)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row2 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 2.847 / 3.011 / 3.011 |

- row2-baseline: 3 x `tests/integration/test_run_activation.py:<n> AssertionError: assert 'outcome_unknown' == 'passed'
  
  - passed
  + outcome_unknown`

**row2-baseline boundary observations:**

- dispatch_max_dur_ms: `{"max": 52.751, "median": 52.323, "min": 50.93, "n": 3, "p95": 52.751}`
- dispatch_median_dur_ms: `{"max": 0.038, "median": 0.036, "min": 0.035, "n": 3, "p95": 0.038}`
- dispatch_min_margin_ms: `{"max": 45.514, "median": 41.028, "min": 18.539, "n": 3, "p95": 45.514}`
- executions_with_over_budget_dispatch: `3`
- executions_with_poisoned_bridge: `3`
- protection_dur_ms: `{"max": 2092.471, "median": 2043.113, "min": 2011.754, "n": 3, "p95": 2092.471}`
- protection_safe_state: `{"unknown": 3}`
- terminal_outcomes_at_rest: `{"outcome_unknown": 3}`
- subscribe_refused_logged: `3`
- other_warning_log_lines: `{}`

## Venue: linux-p3a-row3-probe-stall

Image: `container (no image label available)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row3 | baseline | 6 | 4 | 2 | 0 | 0 | 2/6 (upper bound 72.9%) | 2.332 / 6.422 / 6.422 |

- row3-baseline: 2 x `tests/cli/test_lifecycle.py:<n> AssertionError: the plain refusal must be the typed run-active one:
  Error: supervision_hold_desync: the daemon exited but the store hold is still held — verify no sec`

**row3-baseline boundary observations:**

- request_written_first: `{"plain": 4, "protective": 2}`
- first_verdict: `{"accepted/protective": 2, "refused/plain": 4}`
- plain_cli: `{"raised LifecycleError": 3, "returned stopped=True mode=protective note=True": 3}`
- protective_cli: `{"raised LifecycleError": 4, "returned stopped=True mode=protective note=False": 2}`
- identity_verdicts: `{"ours": 6}`
- post_exit_probe_gap_ms: `{"max": 11.472, "median": 0.317, "min": 0.093, "n": 5, "p95": 11.472}`
- max_probe_duration_us: `{"max": 256069.5, "median": 254731.7, "min": 253343.7, "n": 5, "p95": 256069.5}`
- post_exit_probe_margin_ms: `{"max": -244.597, "median": -253.251, "min": -254.578, "n": 5, "p95": -244.597}`
- executions_with_overlapping_post_exit_probes: `5`
- post_exit_probes_answered_held: `5`
- hold_desync_raised: `5`
- runs_body_outcome_at_rest: `{"cancelled": 5, "completed": 1}`

## Venue: linux-p3x-row3-plain-250ms-late

Image: `container (no image label available)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row3 | baseline | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 2.407 / 2.747 / 2.747 |

**row3-baseline boundary observations:**

- request_written_first: `{"protective": 3}`
- first_verdict: `{"accepted/protective": 3}`
- plain_cli: `{"returned stopped=True mode=protective note=True": 3}`
- protective_cli: `{"returned stopped=True mode=protective note=False": 3}`
- identity_verdicts: `{"ours": 3}`
- post_exit_probe_gap_ms: `{"max": 103.727, "median": 32.054, "min": 7.399, "n": 3, "p95": 103.727}`
- max_probe_duration_us: `{"max": 19626.3, "median": 6317.1, "min": 3967.7, "n": 3, "p95": 19626.3}`
- post_exit_probe_margin_ms: `{"max": 84.101, "median": 25.737, "min": 3.431, "n": 3, "p95": 84.101}`
- executions_with_overlapping_post_exit_probes: `0`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 3}`

## Venue: linux-p3b-row3-protective-late

Image: `container (no image label available)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row3 | baseline | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 4.251 / 4.531 / 4.531 |

**row3-baseline boundary observations:**

- request_written_first: `{"plain": 3}`
- first_verdict: `{"refused/plain": 3}`
- plain_cli: `{"raised LifecycleError": 3}`
- protective_cli: `{"returned stopped=True mode=protective note=False": 3}`
- identity_verdicts: `{"ours": 3}`
- post_exit_probe_gap_ms: `{}`
- max_probe_duration_us: `{"max": 7076.7, "median": 5720.5, "min": 3454.4, "n": 3, "p95": 7076.7}`
- post_exit_probe_margin_ms: `{}`
- executions_with_overlapping_post_exit_probes: `0`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 3}`

## Venue: linux-p3c-row3-plain-late

Image: `container (no image label available)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row3 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 3.265 / 3.28 / 3.28 |

- row3-baseline: 3 x `tests/cli/test_lifecycle.py:<n> assert ('stopped: True' in 'stopped: False\nstatus: not_running\n' or '"stopped": true' in 'stopped: False\nstatus: not_running\n')`

**row3-baseline boundary observations:**

- request_written_first: `{"None": 3}`
- first_verdict: `{"accepted/protective": 3}`
- plain_cli: `{"returned stopped=False mode=None note=False": 3}`
- protective_cli: `{"returned stopped=True mode=protective note=False": 3}`
- identity_verdicts: `{"absent,ours": 3}`
- post_exit_probe_gap_ms: `{"max": 864.499, "median": 834.192, "min": 666.488, "n": 3, "p95": 864.499}`
- max_probe_duration_us: `{"max": 8141.9, "median": 3870.2, "min": 2496.7, "n": 3, "p95": 8141.9}`
- post_exit_probe_margin_ms: `{"max": 856.357, "median": 831.695, "min": 662.618, "n": 3, "p95": 856.357}`
- executions_with_overlapping_post_exit_probes: `0`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 3}`

## Venue: linux-p4-row4-send-hold

Image: `container (no image label available)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row4 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 6.139 / 6.31 / 6.31 |

- row4-baseline: 3 x `tests/interfaces_ui/test_ui_stream.py:<n> AssertionError: abort did not tear the bridge down: after the 5 s synchronisation budget the registry still reported bridges on ['sim-bench'] for the test ses`

**row4-baseline boundary observations:**

- abort_to_deregister_ms: `{"max": 5055.962, "median": 5050.902, "min": 5034.527, "n": 3, "p95": 5055.962}`
- abort_to_server_connection_lost_ms: `{"max": 0.444, "median": 0.336, "min": 0.242, "n": 3, "p95": 0.444}`
- executions_deregistered_after_5s_budget: `3`
- last_bridge_benches_result: `{"['sim-bench']": 3}`
- reconnect_registers_refused: `0`

## Venue: linux-p4h-row4-bridge-held

Image: `container (no image label available)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row4 | baseline | 3 | 0 | 3 | 0 | 0 | 3/3 (upper bound 100.0%) | 6.243 / 6.357 / 6.357 |

- row4-baseline: 3 x `tests/interfaces_ui/test_ui_stream.py:<n> AssertionError: abort did not tear the bridge down: after the 5 s synchronisation budget the registry still reported bridges on ['sim-bench'] for the test ses`

**row4-baseline boundary observations:**

- abort_to_deregister_ms: `{"max": 1.153, "median": 0.736, "min": 0.728, "n": 3, "p95": 1.153}`
- abort_to_server_connection_lost_ms: `{"max": 0.792, "median": 0.356, "min": 0.245, "n": 3, "p95": 0.792}`
- executions_deregistered_after_5s_budget: `0`
- last_bridge_benches_result: `{"['sim-bench']": 3}`
- reconnect_registers_refused: `0`
