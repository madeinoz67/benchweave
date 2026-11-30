## Venue: macos-host

Image: `bare host, no container image`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row1 | baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 0.835 / 1.33 / 1.49 |
| row1 | loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 1.185 / 1.64 / 1.792 |
| row2 | baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 0.568 / 0.912 / 1.07 |
| row2 | loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 0.766 / 1.207 / 1.269 |
| row3 | baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 4.223 / 6.401 / 6.43 |
| row3 | loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 3.45 / 7.641 / 7.732 |
| row4 | baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 1.01 / 1.131 / 1.28 |
| row4 | loaded | 30 | 29 | 1 | 0 | 0 | 1/30 (upper bound 14.9%) | 1.268 / 1.94 / 6.163 |

- row4-loaded: 1 x `tests/interfaces_ui/test_ui_stream.py:<n> AssertionError: abort did not tear the bridge down
assert <n>.<n> < <n>.<n>
 +  where <n>.<n> = <built-in function monotonic>()
 +    where <built-in function`

**row1-baseline boundary observations:**

- retention_attempts: `{"max": 34, "median": 34.0, "min": 34, "n": 30, "p95": 34}`
- retention_rejections: `{"max": 24, "median": 24.0, "min": 24, "n": 30, "p95": 24}`
- executions_where_quota_never_reached: `0`
- executions_where_gap_was_appended: `30`
- gap_after_terminal_projection_ms: `{"max": 5.605, "median": 0.528, "min": 0.357, "n": 30, "p95": 2.887}`
- gap_after_terminal_first_visible_ms: `{"max": -27.975, "median": -158.243, "min": -172.813, "n": 30, "p95": -85.864}`
- test_reads_saw_gap: `{"True": 30}`
- first_bench_read_minus_gap_ms: `{"max": 184.159, "median": 161.529, "min": 38.028, "n": 30, "p95": 178.627}`

**row1-loaded boundary observations:**

- retention_attempts: `{"max": 34, "median": 34.0, "min": 34, "n": 30, "p95": 34}`
- retention_rejections: `{"max": 24, "median": 24.0, "min": 24, "n": 30, "p95": 24}`
- executions_where_quota_never_reached: `0`
- executions_where_gap_was_appended: `30`
- gap_after_terminal_projection_ms: `{"max": 5.507, "median": 0.427, "min": 0.354, "n": 30, "p95": 2.815}`
- gap_after_terminal_first_visible_ms: `{"max": -108.533, "median": -157.111, "min": -205.878, "n": 30, "p95": -121.908}`
- test_reads_saw_gap: `{"True": 30}`
- first_bench_read_minus_gap_ms: `{"max": 231.161, "median": 162.773, "min": 116.661, "n": 30, "p95": 209.797}`

**row2-baseline boundary observations:**

- dispatch_max_dur_ms: `{"max": 6.406, "median": 0.897, "min": 0.204, "n": 30, "p95": 5.178}`
- dispatch_median_dur_ms: `{"max": 0.636, "median": 0.131, "min": 0.081, "n": 30, "p95": 0.485}`
- dispatch_min_margin_ms: `{"max": 49.986, "median": 49.969, "min": 48.017, "n": 30, "p95": 49.986}`
- executions_with_over_budget_dispatch: `0`
- executions_with_poisoned_bridge: `0`
- protection_dur_ms: `{"max": 134.63, "median": 110.976, "min": 103.137, "n": 30, "p95": 124.278}`
- protection_safe_state: `{"verified": 30}`
- terminal_outcomes_at_rest: `{"passed": 30}`
- subscribe_refused_logged: `30`
- other_warning_log_lines: `{}`

**row2-loaded boundary observations:**

- dispatch_max_dur_ms: `{"max": 23.868, "median": 8.576, "min": 0.982, "n": 30, "p95": 21.615}`
- dispatch_median_dur_ms: `{"max": 1.356, "median": 0.343, "min": 0.118, "n": 30, "p95": 1.256}`
- dispatch_min_margin_ms: `{"max": 49.981, "median": 49.963, "min": 49.16, "n": 30, "p95": 49.98}`
- executions_with_over_budget_dispatch: `0`
- executions_with_poisoned_bridge: `0`
- protection_dur_ms: `{"max": 161.808, "median": 115.04, "min": 107.547, "n": 30, "p95": 155.069}`
- protection_safe_state: `{"verified": 30}`
- terminal_outcomes_at_rest: `{"passed": 30}`
- subscribe_refused_logged: `30`
- other_warning_log_lines: `{}`

**row3-baseline boundary observations:**

- request_written_first: `{"plain": 15, "protective": 15}`
- first_verdict: `{"accepted/protective": 16, "refused/plain": 14}`
- plain_cli: `{"raised LifecycleError": 14, "returned stopped=True mode=protective note=True": 16}`
- protective_cli: `{"raised LifecycleError": 14, "returned stopped=True mode=protective note=False": 16}`
- identity_verdicts: `{"ours": 30}`
- post_exit_probe_gap_ms: `{"max": 123.835, "median": 2.821, "min": 0.44, "n": 16, "p95": 123.835}`
- max_probe_duration_us: `{"max": 3618.0, "median": 130.5, "min": 86.0, "n": 16, "p95": 3618.0}`
- post_exit_probe_margin_ms: `{"max": 123.368, "median": 2.229, "min": -0.359, "n": 16, "p95": 123.368}`
- executions_with_overlapping_post_exit_probes: `2`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 16, "completed": 14}`

**row3-loaded boundary observations:**

- request_written_first: `{"plain": 13, "protective": 17}`
- first_verdict: `{"accepted/protective": 16, "refused/plain": 14}`
- plain_cli: `{"raised LifecycleError": 6, "returned stopped=True mode=protective note=True": 24}`
- protective_cli: `{"raised LifecycleError": 6, "returned stopped=True mode=protective note=False": 24}`
- identity_verdicts: `{"ours": 30}`
- post_exit_probe_gap_ms: `{"max": 198.067, "median": 4.171, "min": 0.002, "n": 24, "p95": 150.843}`
- max_probe_duration_us: `{"max": 1493.0, "median": 209.5, "min": 90.0, "n": 24, "p95": 980.0}`
- post_exit_probe_margin_ms: `{"max": 197.949, "median": 3.519, "min": -0.425, "n": 24, "p95": 150.605}`
- executions_with_overlapping_post_exit_probes: `4`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 24, "completed": 6}`

**row4-baseline boundary observations:**

- abort_to_deregister_ms: `{"max": 7.17, "median": 1.252, "min": 0.554, "n": 30, "p95": 5.263}`
- abort_to_server_connection_lost_ms: `{"max": 3.161, "median": 0.292, "min": 0.13, "n": 30, "p95": 2.703}`
- executions_deregistered_after_5s_budget: `0`
- last_bridge_benches_result: `{"[]": 30}`
- reconnect_registers_refused: `0`

**row4-loaded boundary observations:**

- abort_to_deregister_ms: `{"max": 5100.842, "median": 4.03, "min": 0.636, "n": 30, "p95": 82.169}`
- abort_to_server_connection_lost_ms: `{"max": 21.718, "median": 0.47, "min": 0.143, "n": 30, "p95": 20.381}`
- executions_deregistered_after_5s_budget: `1`
- last_bridge_benches_result: `{"['sim-bench']": 1, "[]": 29}`
- reconnect_registers_refused: `0`
