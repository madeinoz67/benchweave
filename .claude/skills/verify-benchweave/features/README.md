# BenchWeave verification map

This directory is the maintained source for verifying the user-facing
behavior of the BenchWeave gateway. Read this index before driving the
gateway, then use the matching feature file as the recipe.

Coverage is checked against the three authorities: the CLI registrations in
`src/benchweave/cli/commands.py`, the route table in
`src/benchweave/interfaces/ui_routes.py`, and `docs/operator-guide.md`.
Every registered command and every user-visible UI page is named by at least
one file below.

## Baseline preconditions

- You are at the root of the checkout under test, and `uv sync --locked` has
  run there (`UV_PROJECT_ENVIRONMENT=venv`; `BW_VERIFY_VENV` overrides).
- One run exists: `helpers/new-run.sh <slug>` printed `run_dir=`, `data_dir=`
  and `run_id=`, `helpers/launch.sh "$run_dir"` exited 0 within its 60 s
  deadline, and you completed the browser half of readiness
  (`[data-bw-bench-list]` at `/ui/`, screenshot in `logs/`).
- The baseline store is FRESH: the gateway admits the startup fixture
  lattice at boot, so it presents exactly one idle bench (`sim-bench`) and
  no runs and no changes. The fresh-store comparison (CLI inventory vs
  signed-in UI, same gateway id) is the first proof of every run.
- Never drive a data directory or a gateway this run did not create.

## Driving conventions

- Every CLI step goes through `helpers/step.sh "$run_dir" <label> -- …` with
  `uv run --no-sync benchweave …`.
- Gateway-remote commands take `--gateway "$base_url"` and their token via
  `--env BENCHWEAVE_TOKEN=…`, with the token exported in `BW_VERIFY_REDACT`.
- `token` and `ui-login` never pass through `step.sh` (their stdout is a
  credential).
- Treat every command as literal; keep quoted ids and flags unchanged.
- A typed refusal (exit 1, `prefix:` message) is evidence too. Record it; do
  not route around it.
- Browser assertions use `data-bw-*` attributes and page paths, never
  screen-scraped prose.

## Proof and skip reporting

- Capture the action and the resulting state, not only the final output.
- A write's proof is the `--json` envelope plus a second read that shows it
  landed (a `status`, the UI page, or an at-rest command).
- The empty-store comparison proof names BOTH sides' gateway id.
- Report an unreachable entry point with the attempted command and the unmet
  precondition; report a known problem as a known problem.
- Do not report a skipped entry point as verified through a different path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the
user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with the gateway harness` starts with `Preconditions:` and
   uses labeled bullets that pair each user action with an exact command or
   selector and an observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation details out of the map. Name only user paths, stable
handles, required state, commands, and observable proof.

## Features

- [Lifecycle](./lifecycle.md) covers `setup`, `serve`/`start`/`stop`/
  `restart`, `status --data-dir`, `service install`, and the supervision
  file family.
- [UI authentication](./ui-auth.md) covers `token`, `ui-login`, the one-use
  code exchange, the session, `logout`, and scope/session refusals.
- [Bench inventory and pages](./bench-inventory.md) covers the UI index,
  `status --gateway`, and the bench/device/run/evidence/document/artifact
  read pages.
- [Controls and changes](./controls.md) covers the lease panel, staging,
  arm/disarm, run start/check/cancel, and the change flow.
- [Demo and report](./demo-run.md) covers `demo --gateway` and `report`.
- [Triage and at-rest care](./triage-and-atrest.md) covers `doctor`, `logs`,
  `backup`, `restore`, `verify`, `retention`, `dispose` and `evidence`.
