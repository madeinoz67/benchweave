# Bench inventory and read pages

The UI index lists the benches the caller may see; every noun has a read
page. The CLI's live REST view returns the same inventory. On a fresh store
both are empty, and proving BOTH empty — for the same gateway id — is the
run's first proof (the ADR's acceptance comparison).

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

- Empty-store comparison (record the CLI side; screenshot the UI side):
  `step.sh "$run_dir" status-empty --env BENCHWEAVE_TOKEN="$TOKEN" --
  uv run --no-sync benchweave status --gateway "$base_url" --json` →
  `benches` with an empty `items` list and `gateway.gateway_id` equal to
  the manifest's; the UI shows `[data-bw-bench-empty]` inside
  `[data-bw-bench-list]`. Name both gateway ids in `summary.md` — same
  gateway or it proves nothing.
- After the demo creates a bench (demo-run.md): the index shows one
  `[data-bw-bench]` row whose `[data-bw-bench-id]` equals the CLI
  `benches.items[0].bench_id`; click through to the bench page
  (`[data-bw-bench-page]`, `[data-bw-bench-facts]`,
  `[data-bw-bench-generation]`).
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
- Pages outside the session's scope show `[data-bw-failure]` refusal rows
  with a correlation id — expected shape, not a bug.
- Artifact downloads run the digest check first; a failed digest is a
  refusal, proof that the check is armed.
- Deep links to a run that a concurrent restart invalidated re-render as
  refusals (sessions and streams die with the gateway) — re-login first.
