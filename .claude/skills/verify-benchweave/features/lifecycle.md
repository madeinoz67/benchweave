# Lifecycle

An operator initializes a data directory, starts the gateway on it in the
background, asks what state it is in, and stops it. Everything a verify run
itself depends on, proven here as a user feature.

## Sub-features

- `setup` — create the at-rest store and the 0600 credential file.
- `start`/`stop`/`restart` — detached lifecycle verbs with typed refusals.
- `status-lifecycle` — pid verdict, hold verdict, log destination.
- `service-install` — render the systemd unit / launchd plist (at rest only).
- `supervision-files` — the `<dir>.pid/.stop/.log/.supervision.jsonl` family.

## How to get to it (user POV)

- `benchweave setup --data-dir <dir>` (first contact with a new directory).
- `benchweave start|stop|restart --data-dir <dir> [--host H] [--port P]`.
- `benchweave status --data-dir <dir>` (exactly one of `--data-dir`/
  `--gateway`; neither or both is a typed refusal).
- `benchweave service install --data-dir <dir> [--unit-output F]`.

## Driving it with the gateway harness

Preconditions: one scaffolded run (`new-run.sh` + `launch.sh`), gateway
live, `$run_dir`/`$data_dir`/`$base_url` sourced.

- Setup a SECOND fresh directory, recorded:
  `step.sh "$run_dir" setup-second -- uv run --no-sync benchweave setup
  --data-dir "$data_dir-s2" --json` → exit 0, payload names `db_path` and
  `secret_file`, and the secret is never in the output (no `--show-secret`).
- Start refuses a second start on a live store:
  `step.sh "$run_dir" start-refuses-live -- uv run --no-sync benchweave
  start --data-dir "$data_dir" --host 127.0.0.1 --port 9` → exit 1 with the
  already-running refusal naming the verified pid. Nothing changes.
- Status lifecycle verdicts, recorded:
  `step.sh "$run_dir" status-ours -- uv run --no-sync benchweave status
  --data-dir "$data_dir" --json` → `pid.verdict` is `ours`, `pid.pid` and
  `pid.gateway_id` equal `manifest.json`, `hold.held` is true.
- Status polymodal refusal, recorded: run `status --data-dir X --gateway Y`
  together (and with neither) → exit 1, the exclusive-flags message.
- Restart IN RUN, through the helper (never the bare verb — see Gotchas):
  `.claude/skills/verify-benchweave/helpers/restart.sh "$run_dir"` →
  exit 0; the recorded step shows the stopped+started envelope, the new
  daemon keeps the run's OWN host and port, and the manifest's identity
  chain gains the new pid (top-level pid/gateway_id stay LATEST). Then
  `status --data-dir --json` (recorded) shows the new pid with verdict
  `ours`, and `doctor.sh "$run_dir"` still exits 0. Every browser session
  died with the old process: re-mint and re-login before further UI drives.
- Plain stop of an idle gateway is `cleanup.sh`'s own step. After any manual
  stop, re-run `status --data-dir` and record `pid.verdict` no longer
  `ours`.
- Service install renders at rest: it REFUSES while the gateway is live
  (record the typed refusal, exit 1); after cleanup, `service install
  --data-dir … --unit-output "$run_dir/logs/unit.rendered"` → exit 0 and the
  rendered file exists in evidence.
- Supervision family: `ls -l "${data_dir}".*` beside the data dir →
  `.pid`, `.log`, `.supervision.jsonl` exist, all mode 0600; the pidfile's
  JSON names the manifest's pid and gateway id.

## Gotchas

- `start` readiness is HOLD-ACQUIRED (pidfile), not serving readiness; the
  serving proof is the authenticated status + signed-in browser.
- NEVER restart with the bare `benchweave restart --data-dir …` inside a
  run: it restarts onto the DEFAULT port (8125), stranding the run's
  `base_url` — and wherever that port is taken, the new daemon dies right
  after start-reported readiness — and the manifest keeps the launch pid,
  so `cleanup.sh` then refuses forever (the run is uncleanable). Always
  `helpers/restart.sh "$run_dir"`, which pins the run's host/port and
  records the new identity. A restart done by any OTHER path leaves a
  stale manifest; cleanup refuses on the mismatch (correctly — re-drive
  through the helper or tear down manually via the product stop).
- Plain `stop` REFUSES (typed `stop_refused_run_active:`) while a run is
  live — that refusal is correct behaviour, and `--protective` cancels the
  run through its safe transition (a deliberate human verb; never use it in
  a verification run against a bench you care about).
- A data directory with no store refuses `start` (it must not silently
  create one) — proof needs `setup` first.
- `service install` writes to system paths by default; always pass
  `--unit-output`/`--plist-output` into the evidence directory.
