# Bench inventory and read pages

The UI index lists the benches the caller may see; every noun has a read
page. The CLI's live REST view returns the same inventory. On a fresh store
the gateway admits the startup fixture lattice at boot, so the inventory a
fresh run presents is exactly one idle bench (`sim-bench`); proving the CLI
inventory and the signed-in UI agree on it — for the same gateway id — is
the run's first proof (the ADR's acceptance comparison; "empty" there means
the fresh store, which presents the admitted startup bench and nothing
else: no runs, no changes).

## Sub-features

- `index` — the bench list page at `/ui/`.
- `status-live` — authenticated `status --gateway --json`.
- `bench-page` — one bench, its devices and its events.
- `device-page` — descriptor facts and reading tiles.
- `run/request pages` — run state, outcome, terminal record.
- `evidence/document/artifact pages` — retained proof objects.
- `events-stream` — the SSE live events view.

## How to get to it (user POV)

- Browser: `/ui/` (index), `/ui/benches/{id}`, `/ui/benches/{id}/devices/{d}`,
  `/ui/runs/{r}`, `/ui/requests/{rq}`, `/ui/evidence/{e}`,
  `/ui/documents/{sha256}`, `/ui/artifacts/{a}`.
- CLI: `benchweave status --gateway <url> --token <t> --json`.

## Driving it with the gateway harness

Preconditions: launched run, signed-in browser session (ui-auth.md).

- Fresh-store comparison (record the CLI side; screenshot the UI side):
  `step.sh "$run_dir" status-fresh --env BENCHWEAVE_TOKEN="$TOKEN" --
  uv run --no-sync benchweave status --gateway "$base_url" --json` →
  `benches.items` is exactly the admitted startup bench (`sim-bench`,
  idle) and `gateway.gateway_id` equals the manifest's; the UI shows one
  row inside `[data-bw-bench-list]` whose `data-bw-bench` ATTRIBUTE reads
  `sim-bench` (the index carries the id in the attribute value;
  `[data-bw-bench-id]` is the bench page's own handle, on
  `[data-bw-bench-page]`). Name both gateway ids in `summary.md` —
  same gateway or it proves nothing. (A store that presents NO benches
  shows `[data-bw-bench-empty]` instead — the selector to assert when a
  run really does start empty.)
- After the demo creates a bench (demo-run.md): the index shows one
  `[data-bw-bench]` row whose ATTRIBUTE value equals the CLI
  `benches.items[0].bench_id`; click through to the bench page
  (`[data-bw-bench-page]`, whose `data-bw-bench-id` attribute carries the
  id, plus `[data-bw-bench-facts]`, `[data-bw-bench-generation]`).
- Device page: `[data-bw-device-list]` rows link to
  `/ui/benches/{b}/devices/{d}`; `[data-bw-device-facts]` shows the
  descriptor sha; reading tiles show `Unavailable` when no run kept an
  observation (the fresh case — that is correct, not a bug).
- Run page: `/ui/runs/{run_id}` from the demo's `run_id` —
  `[data-bw-run-state]` reaches a terminal state, `[data-bw-run-outcome]`
  present, `[data-bw-run-terminal]` names the terminal record. The request
  page `/ui/requests/{request_id}` cross-links it
  (`[data-bw-request-run]`).
- Live events: the bench page's `[data-bw-live-events]` region with
  `[data-bw-stream-url]` pointing at the SSE route; during a run, rows
  appear (`[data-bw-event-row]`, `[data-bw-event-kind]`).
- Unknown id: `/ui/runs/does-not-exist` renders the not-found refusal page
  (record the status code and the refusal shape), never a stack trace.

## Gotchas

- The index lists only benches the CALLER may see; an observe session on a
  fresh store legitimately shows the empty row.
- Pages outside the session's scope show the refusal block —
  `[data-bw-refusal-code]` with the code as its attribute value and
  `[data-bw-refusal-what]` text — an expected shape, not a bug.
  (`[data-bw-failure]` is the operation-failure page shape, a different
  thing.)
- Artifact downloads run the digest check first; a failed digest is a
  refusal, proof that the check is armed.
- Deep links to a run that a concurrent restart invalidated re-render as
  refusals (sessions and streams die with the gateway) — re-login first.
