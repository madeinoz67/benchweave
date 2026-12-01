# ADR 0449 — Adopt the preview fixture captures design

Status: Proposed

## Decision record

Adopt §3.2 and the Slice 2 acceptance rule in §7 of the [2026-10-12 preview fidelity design](https://github.com/madeinoz67/benchweave/blob/b1de4043deafc4e29ffbcadc90eefd0b2ec34990/.claude/deep-review/2026-10-12-issue449-preview-fidelity-design.md) as the design of record for [#449](https://github.com/madeinoz67/benchweave/issues/449). Apply the refute constraints recorded in the [Triage handoff](https://github.com/madeinoz67/benchweave/issues/449#issuecomment-7310676376): sample rate is required whenever a trigger or cursors are present, and a fixture-backed dataset binding whose capture is omitted must refuse explicitly. Wire-side captures stay deferred under D7.

Slices 1 and 3 from the same design shipped in [SDK PR #144](https://github.com/madeinoz67/benchweave-sdk/pull/144) and [SDK PR #151](https://github.com/madeinoz67/benchweave-sdk/pull/151). Those merges establish the predecessor implementations. Slice 2 requires its own recorded acceptance before dispatch.
