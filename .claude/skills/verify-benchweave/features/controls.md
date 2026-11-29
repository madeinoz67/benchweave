# Controls and changes

The bench page's control region carries the lease panel (take, renew,
release), the staging panel (stage, arm, disarm, restage), the run controls
(check, start, cancel) and the change flow (submit, approval, apply). These
are the gateway's mutating surface, and they are gated: staged work, armed
bench, commissioned envelopes, two-phase confirm.

## Sub-features

- `lease-take/renew/release` — exclusive bench ownership with expiry
  warnings and the session bound.
- `staging` — stage a binding, arm, disarm, restage; staged sha and
  request id.
- `run-check/run-start/run-cancel` — preflight, bounded start, cancel
  through the safe transition.
- `change-flow` — change submit, approval state, apply, acknowledgement.
- `guard-notes` — disabled controls explain why
  (`[data-bw-disabled-reason]`, `[data-bw-guard-note]`).

## How to get to it (user POV)

- The bench page's controls region and staging panel (a browser session of
  control tier or higher); the change pages at `/ui/changes/{id}`.

## Driving it with the gateway harness

Preconditions: launched run; a bench that exists (run the demo first —
demo-run.md); a CONTROL-tier session (`token --scope stg:control`, then
`ui-login` with it); the bench page open.

- Lease take: fill the duration field (milliseconds; it starts at the
  largest legal duration) and activate `[data-bw-lease-take]` → the panel
  shows `[data-bw-lease-facts]` with `[data-bw-lease-holder]` (your
  principal), `[data-bw-lease-expires-at]` and a counting-down
  `[data-bw-lease-remaining-ms]`.
- Lease renew: activate `[data-bw-lease-renew]` → the remaining time
  extends; the field starts at the taken duration.
- Lease release: activate `[data-bw-lease-release]` → the panel returns to
  `[data-bw-lease-none]`.
- Session bound: attempt a duration ending past the session expiry → the
  gateway refuses it; with no legal duration left the controls disable and
  `[data-bw-session-bound-note]` names the expiry and the action.
- Staging: activate `[data-bw-stage-control]` → `[data-bw-staged]` appears
  with `[data-bw-staged-sha]` and `[data-bw-staged-request-id]`; arm via
  `[data-bw-arm-control]` → `[data-bw-armed-text]`; disarm via
  `[data-bw-disarm-control]` returns to the staged state; restage via
  `[data-bw-restage-control]`.
- Run check: activate `[data-bw-check-control]` → `[data-bw-check-state]`
  renders the preflight verdict (`[data-bw-check-gate-note]` when a gate
  blocks).
- Run start: with the bench armed, activate `[data-bw-start-control]` →
  the page moves to the run (`[data-bw-run-started]`); follow the run page
  to a terminal state (bench-inventory.md).
- Run cancel: activate `[data-bw-cancel-control]` on a live run → the
  cancel region (`[data-bw-cancel-region]`) shows the request and the run
  ends through its safe transition.
- Change flow: submit through the change workspace
  (`[data-bw-change-workspace-region]`, `[data-bw-change-submit]`) → the
  change page `/ui/changes/{id}` shows `[data-bw-change-state]`, kind,
  target and generation; approval (`[data-bw-change-approval]` /
  confirm `[data-bw-confirm]` on `[data-bw-confirm-action]`) then apply →
  the state advances and `[data-bw-change-alert-region]` reports it.
- A refusal is evidence: un staged start attempts, taking a lease on a busy
  bench (`[data-bw-lease-other]` shows the holder), acting on a tripped
  bench (`[data-bw-bench-tripped]`) — record the typed refusal and the
  disabled reason.

## Gotchas

- Controls are htmx POSTs carrying the page-delivered CSRF token — drive
  them through the rendered page, never by forging the POST.
- A live run holds the bench: lease and staging refusals while it runs are
  correct. Cancel or wait for terminal state.
- The lease panel polls (`[data-bw-panel-poll-ms]`, 30 s default; faster
  inside warnings) — assert on the refreshed fragment, not a stale one.
- The demo's run leaves the bench idle only after terminal state; check
  `[data-bw-bench-state]` before driving leases.
- Session expiry mid-drive disables take/renew with the session-bound note
  — re-login and take a fresh lease rather than fighting the bound.
