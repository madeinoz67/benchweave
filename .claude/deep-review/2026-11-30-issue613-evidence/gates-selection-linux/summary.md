## Venue: linux-vm-gates

Image: `ghcr.io/astral-sh/uv:python3.13-bookworm@sha256:cbea2305af8b98492add6e0e3ef77bee15a156d00fc6e47c4b890a91f25608d9 (podman machine VM: Fedora CoreOS 44, kernel 7.1.3-200.fc44.aarch64, 5 vCPU, 10.7 GiB)`

| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | Failure rate (95% upper) | Test time median / p95 / max (s) |
|---|---|---|---|---|---|---|---|---|
| row1 | baseline | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 0.765 / 0.798 / 0.798 |
| row1 | loaded | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 0.978 / 1.368 / 1.368 |
| row2 | baseline | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 0.551 / 0.586 / 0.586 |
| row2 | loaded | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 0.708 / 0.763 / 0.763 |
| row3 | baseline | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 6.148 / 6.366 / 6.366 |
| row3 | loaded | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 3.62 / 9.306 / 9.306 |
| row4 | baseline | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 0.564 / 0.565 / 0.565 |
| row4 | loaded | 3 | 3 | 0 | 0 | 0 | 0/3 (upper bound 63.2%) | 0.646 / 0.691 / 0.691 |

**row1-baseline boundary observations:**

- retention_attempts: `{"max": 34, "median": 34, "min": 34, "n": 3, "p95": 34}`
- retention_rejections: `{"max": 24, "median": 24, "min": 24, "n": 3, "p95": 24}`
- executions_where_quota_never_reached: `0`
- executions_where_gap_was_appended: `3`
- gap_after_terminal_projection_ms: `{"max": 2.353, "median": 1.576, "min": 1.215, "n": 3, "p95": 2.353}`
- gap_after_terminal_first_visible_ms: `{"max": -93.737, "median": -115.981, "min": -124.39, "n": 3, "p95": -93.737}`
- test_reads_saw_gap: `{"True": 3}`
- first_bench_read_minus_gap_ms: `{"max": 126.046, "median": 117.883, "min": 95.428, "n": 3, "p95": 126.046}`

**row1-loaded boundary observations:**

- retention_attempts: `{"max": 34, "median": 34, "min": 34, "n": 3, "p95": 34}`
- retention_rejections: `{"max": 24, "median": 24, "min": 24, "n": 3, "p95": 24}`
- executions_where_quota_never_reached: `0`
- executions_where_gap_was_appended: `3`
- gap_after_terminal_projection_ms: `{"max": 9.045, "median": 4.938, "min": 1.42, "n": 3, "p95": 9.045}`
- gap_after_terminal_first_visible_ms: `{"max": -7.633, "median": -28.73, "min": -137.31, "n": 3, "p95": -7.633}`
- test_reads_saw_gap: `{"True": 3}`
- first_bench_read_minus_gap_ms: `{"max": 138.808, "median": 33.286, "min": 9.34, "n": 3, "p95": 138.808}`

**row2-baseline boundary observations:**

- dispatch_max_dur_ms: `{"max": 0.339, "median": 0.302, "min": 0.241, "n": 3, "p95": 0.339}`
- dispatch_median_dur_ms: `{"max": 0.154, "median": 0.152, "min": 0.111, "n": 3, "p95": 0.154}`
- dispatch_min_margin_ms: `{"max": 49.975, "median": 49.971, "min": 49.97, "n": 3, "p95": 49.975}`
- executions_with_over_budget_dispatch: `0`
- executions_with_poisoned_bridge: `0`
- protection_dur_ms: `{"max": 126.924, "median": 113.706, "min": 108.181, "n": 3, "p95": 126.924}`
- protection_safe_state: `{"verified": 3}`
- terminal_outcomes_at_rest: `{"passed": 3}`
- subscribe_refused_logged: `3`
- other_warning_log_lines: `{}`

**row2-loaded boundary observations:**

- dispatch_max_dur_ms: `{"max": 0.446, "median": 0.376, "min": 0.273, "n": 3, "p95": 0.446}`
- dispatch_median_dur_ms: `{"max": 0.131, "median": 0.116, "min": 0.098, "n": 3, "p95": 0.131}`
- dispatch_min_margin_ms: `{"max": 49.965, "median": 49.944, "min": 49.931, "n": 3, "p95": 49.965}`
- executions_with_over_budget_dispatch: `0`
- executions_with_poisoned_bridge: `0`
- protection_dur_ms: `{"max": 128.446, "median": 118.296, "min": 113.921, "n": 3, "p95": 128.446}`
- protection_safe_state: `{"verified": 3}`
- terminal_outcomes_at_rest: `{"passed": 3}`
- subscribe_refused_logged: `3`
- other_warning_log_lines: `{}`

**row3-baseline boundary observations:**

- request_written_first: `{"protective": 3}`
- first_verdict: `{"accepted/protective": 3}`
- plain_cli: `{"returned stopped=True mode=plain note=False": 3}`
- protective_cli: `{"raised LifecycleError": 3}`
- identity_verdicts: `{"absent,dead,ours": 3}`
- post_exit_probe_gap_ms: `{"max": 141556.943, "median": 135128.796, "min": 131984.14, "n": 3, "p95": 141556.943}`
- max_probe_duration_us: `{"max": 1650.0, "median": 1138.7, "min": 687.8, "n": 3, "p95": 1650.0}`
- post_exit_probe_margin_ms: `{"max": 141556.255, "median": 135127.146, "min": 131983.001, "n": 3, "p95": 141556.255}`
- executions_with_overlapping_post_exit_probes: `0`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{}`

**row3-loaded boundary observations:**

- request_written_first: `{"protective": 3}`
- first_verdict: `{"accepted/protective": 3}`
- plain_cli: `{"returned stopped=True mode=plain note=False": 3}`
- protective_cli: `{"raised LifecycleError": 3}`
- identity_verdicts: `{"absent,dead,ours": 3}`
- post_exit_probe_gap_ms: `{"max": 131029.832, "median": 123034.555, "min": 108065.676, "n": 3, "p95": 131029.832}`
- max_probe_duration_us: `{"max": 67958.3, "median": 5758.6, "min": 2146.8, "n": 3, "p95": 67958.3}`
- post_exit_probe_margin_ms: `{"max": 131024.073, "median": 123032.408, "min": 107997.718, "n": 3, "p95": 131024.073}`
- executions_with_overlapping_post_exit_probes: `0`
- post_exit_probes_answered_held: `0`
- hold_desync_raised: `0`
- runs_body_outcome_at_rest: `{}`

**row4-baseline boundary observations:**

- abort_to_deregister_ms: `{"max": 0.582, "median": 0.48, "min": 0.473, "n": 3, "p95": 0.582}`
- abort_to_server_connection_lost_ms: `{"max": 0.185, "median": 0.16, "min": 0.152, "n": 3, "p95": 0.185}`
- executions_deregistered_after_5s_budget: `0`
- last_bridge_benches_result: `{"[]": 3}`
- reconnect_registers_refused: `0`

**row4-loaded boundary observations:**

- abort_to_deregister_ms: `{"max": 0.671, "median": 0.671, "min": 0.671, "n": 1, "p95": 0.671}`
- abort_to_server_connection_lost_ms: `{"max": 0.195, "median": 0.195, "min": 0.195, "n": 1, "p95": 0.195}`
- executions_deregistered_after_5s_budget: `0`
- last_bridge_benches_result: `{"[]": 3}`
- reconnect_registers_refused: `0`
