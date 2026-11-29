---
name: verify-benchweave
description: Drive the BenchWeave gateway for real to prove a change works — launch an isolated gateway from a fresh data directory, doctor it, exercise the CLI and the signed-in browser UI (bench inventory, demo run, triage, at-rest care), capture credential-free evidence, and clean up without deleting the proof. Use when verifying a change to the gateway's CLI, lifecycle, REST/UI interfaces, store or supervision end to end, or when answering "does this still work?" before a PR.
---

# Verify BenchWeave

BenchWeave is a Python gateway (`benchweave`, a click CLI over a FastAPI app)
serving a REST API at `/v1`, an operator browser UI at `/ui/`, and an MCP
transport, all backed by one at-rest data directory. Proof here means driving
THOSE surfaces the way an operator does — from a fresh, throwaway data
directory on an isolated loopback port — and leaving evidence behind that
survives teardown.

The behavioural suite (`tests/`) proves the internals. This skill proves the
surface. It follows the accepted design in
[`docs/adr/0677-verify-benchweave.md`](../../../docs/adr/0677-verify-benchweave.md).

Run everything from the root of the checkout under verification. Every
gateway invocation goes through `uv run --no-sync` so the exact revision of
the checkout is what runs (a plain `uv run` re-resolves the environment
mid-run).

## Launch

One-time per checkout (the only step that executes the checkout's build
code — **trusted-checkout boundary**: this skill is only as trustworthy as
the checkout you run it on, and a verify run can target someone else's
branch; review it before you sync):

```sh
cd "$(git rev-parse --show-toplevel)"
export UV_PROJECT_ENVIRONMENT=venv   # this repo's venv is ./venv (BW_VERIFY_VENV overrides)
uv sync --locked
```

Scaffold one run and record its identity (creates an evidence directory
inside the checkout at gitignored `.verify/<run-id>/` and a scratch home
outside it, both mode 0700, exclusively):

```sh
.claude/skills/verify-benchweave/helpers/new-run.sh <feature-slug>
# prints, sourceable, and writes the same to .verify/<run-id>/run.env:
#   run_dir=/…/benchweave/.verify/20261129T014525Z-<slug>
#   data_dir=/private/…/bw-gw-verify/20261129T014525Z-<slug>/data
#   run_id=20261129T014525Z-<slug>
```

Then launch the gateway:

```sh
.claude/skills/verify-benchweave/helpers/launch.sh "$run_dir"
# records steps 01-setup, 02-start, 03-lifecycle and prints:
#   manifest=…  base_url=http://127.0.0.1:<port>  pid=…  gateway_id=…  cli_ready_elapsed_s=…
```

`launch.sh` picks a free loopback port, runs `setup` then `start` through
`step.sh`, and polls **authenticated** `status --gateway … --json` until it
returns the bench inventory, within a **60-second deadline** from the start
verb. It writes `manifest.json` (mode 0600) holding the pid, gateway id,
bind address, paths and revision — the ownership record `doctor` and
`cleanup` require. It never records or echoes the operator token it mints.

**Ready means usable, and the ADR's readiness has two halves.** The CLI half
is proven by `launch.sh` (exit 0 = authenticated inventory returned). The
browser half is yours, immediately after, and the run is not ready until
both hold:

1. Mint a one-use login URL **outside any capture** (its output is a
   credential — never through `step.sh`, never echoed into evidence):
   ```sh
   cd "$(git rev-parse --show-toplevel)"
   LOGIN_URL=$(uv run --no-sync benchweave ui-login \
       --gateway-url "$base_url" --token "$(uv run --no-sync benchweave token --data-dir "$data_dir")")
   ```
2. Open `$LOGIN_URL` in the browser harness. Expect a 303 to `/ui/` and a
   session cookie; the code is single-use and expires in 60 s.
3. Assert `[data-bw-bench-list]` renders at `/ui/` for THIS gateway (a
   fresh store presents the admitted startup bench `sim-bench` as one
   `[data-bw-bench]` row; a genuinely empty inventory shows
   `[data-bw-bench-empty]` instead), and screenshot the page into
   `$run_dir/logs/` (e.g. `05-ui-index.png`). The screenshot is the
   browser half of the readiness proof.

## Doctor

When anything looks off, run the read-only check first — it mints no
session and mutates no gateway state:

```sh
.claude/skills/verify-benchweave/helpers/doctor.sh "$run_dir"
```

Exit 0 only when ALL of these positively match: the manifest agrees with
`run.json`; `status --data-dir --json` reports verdict `ours` with the
manifest's pid AND gateway_id; the pid answers `kill -0`; and authenticated
`status --gateway <manifest url> --json` returns the bench inventory with
the SAME gateway_id (a port squatter fails here). Any mismatch, missing
record or unverifiable answer exits 1 — an unknown is never a pass.

The product's own at-rest triage is also read-only and works while the
gateway is live (record it through `step.sh`):

```sh
.claude/skills/verify-benchweave/helpers/step.sh "$run_dir" doctor-cli -- \
  uv run --no-sync benchweave doctor --data-dir "$data_dir" --json
```

## Drive

Two harnesses, one gateway. Record every CLI step through `step.sh`; drive
the UI in the browser harness with the session from Launch.

**CLI.** Every gateway-remote command needs `--gateway "$base_url"` and a
token — pass the token through the environment (`--env BENCHWEAVE_TOKEN=…`)
so it never lands in recorded argv, and export it as a redaction literal:

```sh
TOKEN=$(uv run --no-sync benchweave token --data-dir "$data_dir")
export BW_VERIFY_REDACT="$TOKEN"
.claude/skills/verify-benchweave/helpers/step.sh "$run_dir" status-live \
  --env BENCHWEAVE_TOKEN="$TOKEN" -- \
  uv run --no-sync benchweave status --gateway "$base_url" --json
```

Never send through `step.sh`: `token` (its stdout IS the credential),
`ui-login` (its stdout IS the one-use login URL), or any command with a
credential in argv. A control-tier token (`benchweave token --scope
stg:control …`) is needed for the demo and any mutating drive.

**Browser.** Stable handles, in preference order — the `data-bw-*`
attributes the templates pin, page paths, and JSON fields; never screen
scraping or tab order:

| Handle | Where |
|---|---|
| `[data-bw-bench-list]` / `[data-bw-bench-empty]` | bench inventory, `/ui/` |
| `[data-bw-bench]` / `[data-bw-bench-state]` | one bench row on the index (the id rides the `data-bw-bench` attribute value) |
| `[data-bw-gateway-id]`, `[data-bw-principal]`, `[data-bw-scopes]` | the gateway strip, every page |
| `[data-bw-device-list]` / `[data-bw-device]` | devices, `/ui/benches/{b}/devices/{d}` |
| `[data-bw-run-facts]` / `[data-bw-run-state]` / `[data-bw-run-outcome]` | run page, `/ui/runs/{r}` |
| `[data-bw-change-list]` / `[data-bw-change-state]` | changes, `/ui/changes/{c}` |
| `[data-bw-controls-region]`, `[data-bw-staging]`, `[data-bw-arm-control]` | the lease/run control panels |
| `[data-bw-refusal-code]` / `[data-bw-refusal-what]` | the REFUSAL block (scope/session refusals; the code rides the attribute value) |
| `[data-bw-failure]` / `[data-bw-failure-message]` / `[data-bw-correlation-id]` | the operation-FAILURE page/fragment (a different shape from a refusal) |
| HTTP | `GET /v1` (REST identity); SSE at `/ui/benches/{b}/events/stream` |
| exit codes | 0 accepted, 1 typed refusal, 2 usage error |

A refusal with a typed prefix is often the behaviour being verified. Record
it; do not route around it. Scope-refused pages show the refusal block
(`[data-bw-refusal-code]`/`[data-bw-refusal-what]`) — with an observe-tier
session that is the expected shape, not a bug.

**The feature map is the maintained verification source.** Read
[`features/README.md`](features/README.md) first, then the file for the
feature under test. A proof that drives one convenient entry point is
incomplete when the map lists others.

## Evidence

Everything lands in `$run_dir` (`.verify/<run-id>/`, gitignored, outside the
scratch root so cleanup cannot eat it):

```
run.json          marker + scratch paths (new-run.sh)
run.env           sourceable run identity
manifest.json     pid, gateway_id, bind, revision, elapsed (launch.sh)
logs/NN-<label>.cmd / .out / .code   one row per recorded step (step.sh)
logs/05-ui-index.png                 the signed-in UI proof (you)
logs/doctor-*.json                   doctor's read captures
summary.md        what was driven, what each exit means, what is NOT proven (you)
```

Proof standards for this repo:

- Drive the real user path: the CLI console script and the served UI — not
  `client.py` imported, not test-only endpoints.
- Capture the action AND the resulting state: a write's `--json` envelope
  plus a second read (`status`, `report`, the UI page) that shows it landed.
- An empty-store proof compares the CLI inventory against the signed-in UI
  for the SAME gateway id — that comparison is the ADR's first proof.
- Allowlisted, credential-free evidence only: no tokens, no one-use login
  URLs in any captured output (`BW_VERIFY_REDACT` scrubs what you list).
- State what the run does NOT prove (e.g. an observe-tier session proves
  read pages only; hardware-backed checks need a real bench) in
  `logs/summary.md` rather than letting a green exit imply more.

## Cleanup

```sh
.claude/skills/verify-benchweave/helpers/cleanup.sh "$run_dir"
(cd "$run_dir" && ls logs/ >/dev/null && echo "evidence survives")
```

Cleanup stops ONLY what the run started, through the product's own
`stop --data-dir`, after proving the pidfile still names this run's pid and
gateway id. It refuses — deleting nothing — a run dir without its manifest,
a pidfile naming someone else's gateway, a stop that errors (a live run
refuses plain stop), or state that still reports `running`; it removes only
the scratch home `run.json` recorded, and never the evidence. It ends by
verifying the owned pid is gone, no listener owned by that pid remains on
the port, and the evidence directory is still non-empty.

Kill what you started, never by process name. If you started anything
outside the helpers (a browser, a watcher), close it yourself first.

## Helpers

All five are executable POSIX `sh`; invoke them by path from the checkout
root. Read their headers before changing them — the safety properties live
in the comments.

- `helpers/new-run.sh <slug>` — make the run pair (evidence inside the
  checkout, scratch outside it), 0700, exclusive; validates the slug and
  canonicalises the scratch root before the inside-checkout comparison.
  Prints and writes `run_dir=`, `data_dir=`, `run_id=`.
- `helpers/launch.sh <run-dir>` — setup, start, token (in-process only),
  60 s authenticated-readiness poll, manifest. Refuses a re-launch.
- `helpers/doctor.sh <run-dir>` — the read-only four-check health verdict.
- `helpers/restart.sh <run-dir>` — restart the run's gateway IN PLACE (its
  own host and port; the bare verb's default port would strand the run's
  base_url), then verify the new process identity (verdict `ours`, the
  run's gateway id, a NEW pid) and ATOMICALLY append it to the manifest's
  `identity_chain` with the top-level pid/gateway_id kept LATEST. If the
  new identity does not verify, the manifest is NOT updated and the step
  refuses — unknown never passes. Browser sessions die with the old
  process: re-mint and re-login afterwards.
- `helpers/step.sh <run-dir> <label> [--env K=V]... -- <command...>` —
  record one step: argv one element per line, env KEY NAMES only, output
  redacted of `BW_VERIFY_REDACT` literals, exit code propagated; claims its
  step number exclusively.
- `helpers/cleanup.sh <run-dir>` — manifest-bound teardown; keeps evidence.
