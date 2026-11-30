# ADR 0646 — Promote four class references as one batch

Status: Accepted

## Context

The class-reference sweep ledger reserves L18–L21 against OTDP 0.2.4 and plugin-ui-class-reference 0.6.0. A planned ledger row can satisfy the coverage gate before the reference exists. Acceptance therefore also requires checking each staged reference directly.

## Decision

Use one standards development head and four ordered increments: L18 `embedded_controller`, L19 `switch_matrix`, L20 `spectrum_analyser`, and L21 `vna`. Treat 0.6.0 as the immutable covering baseline. Promote the four increments together as plugin-ui-class-reference 0.7.0 through the governed batch release path. Record the increment commit range and target versions.

For each increment, verify that the staged corpus contains the reference and binds the declared OTDP profile. Include the class reference, mockup and fixture evidence. Require a passing standards check and CI gates for each increment. Stephen Eaton reviews the corpus bytes independently of the author before each increment advances. Automated review can support that review.

Preserve the existing coverage behaviour and G-6 append-only ledger. The standards coordinator owns the BP-0014 rule 5 exception. Record each affected member, reason and owner as explicit structured data in the batch promotion record linked from the issue.

## Options and consequences

One promotion preserves a single consumer version boundary and four evidence checkpoints. Separate releases would create four consumer version boundaries. If an increment fails, hold promotion and repair that increment in staging. Preserve released corpus bytes. A correction after promotion follows the governed successor-version path.

## Approval and evidence

- [Proposed design and increment order](https://github.com/madeinoz67/benchweave/issues/646#issuecomment-7234431060)
- Orca item 32 records Stephen's per-increment corpus-byte review commitment.
- [Owner ruling on the release target and exception ownership](https://github.com/madeinoz67/benchweave/issues/646#issuecomment-7239283395), reaffirmed in Orca board item 59.
- [Execution sequencing](https://github.com/madeinoz67/benchweave/issues/646#issuecomment-7266912775)
