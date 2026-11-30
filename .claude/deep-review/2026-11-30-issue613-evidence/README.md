# Issue #613 evidence tree

author: Stephen Eaton

The records of the ADR 0613 measurement (tasks 2 to 4). The narrative,
the verdicts and the limits are in
[`../2026-11-30-issue613-outcome-measurement.md`](../2026-11-30-issue613-outcome-measurement.md).
`SHA256SUMS` carries the digest of every file here.

## Layout

| Path | What it is |
|---|---|
| `macos-host/records-compact.jsonl` | 240 lines: one per execution of the isolated measurement on the macOS host (4 rows × 2 conditions × 30) |
| `linux-vm/records-compact.jsonl` | 240 lines: the same on the Linux VM |
| `gates-selection-linux/records-compact.jsonl` | The ADR's fallback venue: CI's whole gates selection replayed on the Linux VM, one line per ledger row per replay |
| `probes-macos/`, `probes-linux/` | The causal probes: `records-compact.jsonl` for every probe execution, one full record for a representative trial of each probe, and the summariser's tables |
| `failures/` | The full record and pytest output of every execution of the isolated measurement that did not pass |
| `*/summary.md` | What `summarize.py` prints over the same records: per-row counts, exact rate bounds, timing and boundary observations |

## One line, one execution

A compact line carries the evidence contract: trial id, row and test id, Git
SHA, SDK pin, venue, OS and image, CPU capacity, Python, lockfile digest,
selection, worker count, load profile, elapsed time, the verdict with its
failure signature, and the row's boundary observations. The full record
(the event list, the cross-process traces, post-hoc reads, captured output)
stays in the raw run output on the machine that ran it; `failures/` and the
representative probe records are full records.

Three verdicts never share a count: `failed` (the test's call phase failed),
`phase_error` (setup or teardown failed and the call phase did not) and
`infrastructure_error` (no verdict for the test: the gate wrapper failed, no
junitxml, no probe record, a runner timeout, or a load generator reached its
ceiling).

## Reading the Git SHA in a record

A record names the commit it executed at. The branch was rebuilt on `main`
before the pull request, so those ids are not on it; the harness now lands as
two commits whose `scripts/investigations/613` trees are content-identical to
what ran. Every record also carries the sha256 of each harness file. The
mapping is a table in the narrative, section "What ran".

## Regenerating the tables

From the repository root, with a run directory that holds `records.jsonl`
and `environment.json` from `measure.py`:

```sh
UV_PROJECT_ENVIRONMENT=venv uv run python scripts/investigations/613/summarize.py \
    <run-dir> --markdown summary.md --compact records-compact.jsonl
```

A probe run directory carries `probe.json` with `{"kind": "probe"}`: the summariser then treats a structural zero as expected, not as a dropped arm; a missing or malformed marker never exempts one.
