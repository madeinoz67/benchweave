# ADR 0449 — Adopt the preview fixture captures design

Status: Accepted

## Decision record

Adopt §3.2 and the Slice 2 acceptance rule in §7 of the [2026-10-12 preview fidelity design](https://github.com/madeinoz67/benchweave/blob/15ef658c5aab9f9b47bad50266660d5246f6837e/.claude/deep-review/2026-10-12-issue449-preview-fidelity-design.md) as the design of record for [#449](https://github.com/madeinoz67/benchweave/issues/449). That revision is the unmerged design-branch head and includes the binding addendum.

- A capture that omits a required member must refuse loudly at load. An omitted member never becomes “captured empty”. A dataset binding with no capture block continues to render declared structure. Require sample rate whenever a trigger or cursors are present. Wire-side captures stay deferred under D7.
- The active fixture schema pins its contract version. On adoption of fixture contract 0.2.1, re-stamp both SDK scaffold fixtures and the two LogicPort author fixtures, `logicport-normal` and `logicport-warning`. Re-stamp the author fixtures by hand because `regen-fixtures` refuses author content.
- AC-1 compares the preview output byte-for-byte with the package render built inside the test, `partials.render_lanes(compose_lanes(declaration))`, as specified by AR-1.

The [gate-evidence record](https://github.com/madeinoz67/benchweave/issues/449#issuecomment-7311154582) confirms that the active fixture contract is 0.2.0, 0.2.1 is available with no open development head, G-5 supersedes the design's 24h/48h windows, the range stays `>=0.1.1,<0.3.0`, and Slice 2 remains unbuilt.

Slices 1 and 3 from the same design shipped in [SDK PR #144](https://github.com/madeinoz67/benchweave-sdk/pull/144) and [SDK PR #151](https://github.com/madeinoz67/benchweave-sdk/pull/151). The [owner ruling](https://github.com/madeinoz67/benchweave/issues/449#issuecomment-7314152015) on board item 247 is “revise first, then accept”. The four corrections were verified green on commit `0bed6b36` before the Accepted stamp.
