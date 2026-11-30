## Venue: linux-vm

Image: `ghcr.io/astral-sh/uv:python3.13-bookworm@sha256:cbea2305af8b98492add6e0e3ef77bee15a156d00fc6e47c4b890a91f25608d9 (podman machine VM: Fedora CoreOS 44, kernel 7.1.3-200.fc44.aarch64, 5 vCPU, 10.7 GiB)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row1 | baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 0.965 / 1.726 / 1.861 |
| row1 | loaded | 30 | 28 | 2 | 0 | 0 | 2/30 (upper bound 19.5%) | 1.418 / 3.546 / 3.914 |
| row2 | baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 0.626 / 1.255 / 1.434 |
| row2 | loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 0.953 / 2.259 / 2.323 |
| row3 | baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 2.391 / 8.954 / 8.964 |
| row3 | loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 3.141 / 9.807 / 13.305 |
| row4 | baseline | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 1.121 / 1.318 / 1.373 |
| row4 | loaded | 30 | 30 | 0 | 0 | 0 | 0/30 (upper bound 9.5%) | 1.3 / 2.222 / 2.413 |

- row1-loaded: 2 x `tests/integration/test_event_recovery.py:<n> AssertionError: exactly one evidence_gap, got []
assert 0 == 1
 +  where 0 = len([])`

**row1-baseline boundary observations:**

- retention_attempts: `{"max": 34, "median": 34.0, "min": 34, "n": 30, "p95": 34}`
- retention_rejections: `{"max": 24, "median": 24.0, "min": 24, "n": 30, "p95": 24}`
- executions_where_quota_never_reached: `0`
- executions_where_gap_was_appended: `30`
- gap_after_terminal_projection_ms: `{"max": 37.605, "median": 1.566, "min": 0.895, "n": 30, "p95": 18.879}`
- gap_after_terminal_first_visible_ms: `{"max": -18.558, "median": -127.242, "min": -201.344, "n": 30, "p95": -19.842}`
- test_reads_saw_gap: `{"True": 30}`
- first_bench_read_minus_gap_ms: `{"max": 203.102, "median": 129.11, "min": 20.537, "n": 30, "p95": 195.999}`

**row1-loaded boundary observations:**

- retention_attempts: `{"max": 34, "median": 34.0, "min": 30, "n": 30, "p95": 34}`
- retention_rejections: `{"max": 24, "median": 24.0, "min": 20, "n": 30, "p95": 24}`
- executions_where_quota_never_reached: `0`
- executions_where_gap_was_appended: `30`
- gap_after_terminal_projection_ms: `{"max": 127.672, "median": 9.985, "min": 3.957, "n": 30, "p95": 54.996}`
- gap_after_terminal_first_visible_ms: `{"max": 45.658, "median": -101.584, "min": -188.65, "n": 30, "p95": 25.989}`
- test_reads_saw_gap: `{"False": 2, "True": 28}`
- first_bench_read_minus_gap_ms: `{"max": 199.133, "median": 104.932, "min": -44.033, "n": 30, "p95": 192.438}`

**row2-baseline boundary observations:**

- dispatch_max_dur_ms: `{"max": 1.456, "median": 0.254, "min": 0.187, "n": 30, "p95": 0.904}`
- dispatch_median_dur_ms: `{"max": 0.199, "median": 0.125, "min": 0.077, "n": 30, "p95": 0.186}`
- dispatch_min_margin_ms: `{"max": 49.982, "median": 49.977, "min": 49.844, "n": 30, "p95": 49.981}`
- executions_with_over_budget_dispatch: `0`
- executions_with_poisoned_bridge: `0`
- protection_dur_ms: `{"max": 311.68, "median": 118.438, "min": 108.723, "n": 30, "p95": 228.443}`
- protection_safe_state: `{"verified": 30}`
- terminal_outcomes_at_rest: `{"passed": 30}`
- subscribe_refused_logged: `30`
- other_warning_log_lines: `{}`

**row2-loaded boundary observations:**

- dispatch_max_dur_ms: `{"max": 11.218, "median": 0.358, "min": 0.167, "n": 30, "p95": 10.124}`
- dispatch_median_dur_ms: `{"max": 0.172, "median": 0.116, "min": 0.064, "n": 30, "p95": 0.166}`
- dispatch_min_margin_ms: `{"max": 49.983, "median": 49.978, "min": 46.033, "n": 30, "p95": 49.982}`
- executions_with_over_budget_dispatch: `0`
- executions_with_poisoned_bridge: `0`
- protection_dur_ms: `{"max": 367.114, "median": 168.946, "min": 107.687, "n": 30, "p95": 323.113}`
- protection_safe_state: `{"verified": 30}`
- terminal_outcomes_at_rest: `{"passed": 30}`
- subscribe_refused_logged: `30`
- other_warning_log_lines: `{}`

**row3-baseline boundary observations:**

- request_written_first: `{"plain": 10, "protective": 20}`
- first_verdict: `{"accepted/protective": 17, "refused/plain": 13}`
- plain_cli: `{"raised LifecycleError": 10, "returned stopped=True mode=protective note=True": 20}`
- protective_cli: `{"raised LifecycleError": 10, "returned stopped=True mode=protective note=False": 20}`
- identity_verdicts: `{"ours": 30}`
- post_exit_probe_gap_ms: `{"max": 107.408, "median": 2.595, "min": 0.012, "n": 20, "p95": 107.408}`
- max_probe_duration_us: `{"max": 235.9, "median": 50.85, "min": 46.5, "n": 20, "p95": 235.9}`
- post_exit_probe_margin_ms: `{"max": 107.356, "median": 2.546, "min": -0.037, "n": 20, "p95": 107.356}`
- executions_with_overlapping_post_exit_probes: `1`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 20, "completed": 10}`

**row3-loaded boundary observations:**

- request_written_first: `{"plain": 12, "protective": 18}`
- first_verdict: `{"accepted/protective": 16, "refused/plain": 14}`
- plain_cli: `{"raised LifecycleError": 7, "returned stopped=True mode=protective note=True": 23}`
- protective_cli: `{"raised LifecycleError": 6, "returned stopped=True mode=protective note=False": 24}`
- identity_verdicts: `{"ours": 30}`
- post_exit_probe_gap_ms: `{"max": 153.528, "median": 76.959, "min": 11.593, "n": 23, "p95": 151.065}`
- max_probe_duration_us: `{"max": 399.0, "median": 48.2, "min": 46.6, "n": 24, "p95": 81.7}`
- post_exit_probe_margin_ms: `{"max": 153.478, "median": 76.911, "min": 11.544, "n": 23, "p95": 151.013}`
- executions_with_overlapping_post_exit_probes: `0`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{"cancelled": 24, "completed": 6}`

**row4-baseline boundary observations:**

- abort_to_deregister_ms: `{"max": 3.569, "median": 0.607, "min": 0.306, "n": 30, "p95": 3.023}`
- abort_to_server_connection_lost_ms: `{"max": 52.929, "median": 0.267, "min": 0.159, "n": 30, "p95": 37.747}`
- executions_deregistered_after_5s_budget: `0`
- last_bridge_benches_result: `{"[]": 30}`
- reconnect_registers_refused: `0`

**row4-loaded boundary observations:**

- abort_to_deregister_ms: `{"max": 68.055, "median": 1.073, "min": 0.434, "n": 30, "p95": 62.427}`
- abort_to_server_connection_lost_ms: `{"max": 62.068, "median": 0.686, "min": 0.136, "n": 30, "p95": 58.285}`
- executions_deregistered_after_5s_budget: `0`
- last_bridge_benches_result: `{"[]": 30}`
- reconnect_registers_refused: `0`
