# 0677. Checkout-native gateway verification

- Status: Accepted
- Date: 2026-11-29
- Issue: [#677](https://github.com/madeinoz67/benchweave/issues/677)
- Deciders: Architect (proposal), Stephen Eaton ([Gate 1 approval](https://github.com/madeinoz67/benchweave/issues/677#issuecomment-7247132907))

## Context

QA needs repeatable proof that the gateway works from a clean checkout. The approved proposal uses the existing [gateway commands](https://github.com/madeinoz67/benchweave/blob/e94bdda366ad2ad06f164300692281946a4ef9e0/src/benchweave/cli/commands.py) and [bench list template](https://github.com/madeinoz67/benchweave/blob/e94bdda366ad2ad06f164300692281946a4ef9e0/src/benchweave/interfaces/ui_templates/index.j2).

## Decision and contracts

- Launch with `uv run --no-sync` from the revision under review. Use `setup --data-dir` with a fresh scratch directory and `start --data-dir … --host 127.0.0.1 --port …` on an isolated port. Within 60 seconds, authenticated `status --gateway … --json` must return the bench inventory and the signed-in browser must render `[data-bw-bench-list]` at `/ui/` for the same gateway.
- Doctor is read-only. It checks the recorded process identity and authenticated CLI status, exits zero only with a positive match, and creates no session. Missing, mismatched or unknown evidence fails the corresponding control.
- Store allowlisted transcript fields, CLI results, a screenshot and a summary under gitignored `.verify/<run-id>/`, outside gateway scratch data. Create run directories with mode `0700` from the start. Exclude credentials and one-use login URLs from evidence.
- Bind cleanup to a per-run manifest with PID, process identity, bind address and gateway ID. Refuse any unverifiable ownership without deleting anything. With verified ownership, run `stop --data-dir …` and verify the owned PID and listener are gone. Retain evidence on all paths.

## Options considered

| Option | Consequence |
| --- | --- |
| Checkout-native | Exercises the exact source revision using the existing CLI and a synced environment. |
| Container | Adds isolation and requires a revision-specific image build and identity check. |
| Attach to running gateway | Saves startup time and leaves fresh-store setup, revision and cleanup unproven. |

## Implementation and proof

1. Define launch, doctor and cleanup. Prove invalid ownership refuses cleanup without deletion.
2. Add credential-free evidence capture. Inject synthetic credential markers and verify they are absent from retained output.
3. Add a valid skill name and description, an index and one feature page per user-facing feature. Check the map against CLI registration, UI routes and the operator guide. This can proceed in parallel with launch work once the shared contract is fixed.
4. Run once from a cold checkout through cleanup. Compare the empty CLI and signed-in UI inventories and confirm non-empty evidence survives teardown.

## Stability boundaries, consequences and rollback

Skill files and the evidence ignore rule are the implementation scope. Gateway commands, routes, authentication, schema and production configuration are stability boundaries. The proof needs a synced checkout, local browser and available loopback port. Roll back by reverting the skill and ignore-rule changes. No data migration is required. Keep retained evidence out of version control.
