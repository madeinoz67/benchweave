# 0001. Separate contributor execution restrictions from trust cutover

- **Status:** Accepted
- **Issue:** #228
- **Deciders:** Architect proposed the staged approach. The repository owner approved publishing the ADR.
- **Acceptance dependency:** #647 remains open and gates final Slice 6 acceptance. Satisfied: #647 closed as completed on 2026-11-30 (see Reconciliation).

## Context

Slice 6 of #209 covers CR-40, CR-41, CR-43, CR-44, CR-46 through CR-48, and Q17. The contributor publishing design §4 specifies acceptance F1 through F8.

- `registry/activation.py:load_plugin` takes a cache root, manifest, manifest digest and keyword-only entry path. It checks the implementation inventory and rehashes the entry bytes before execution.
- `interfaces/app.py:_load_sim_plugin` constructs the module path from a name and imports the file. The run factory passes the simulation plan name.
- `interfaces/bootstrap.py:build_registry_session` loads the PEM with `registry/authenticity.py:load_trust_root` before building the resolver. The current load reads the PEM directly. This observation comes from code inspection.

Source paths above are relative to `src/benchweave/`.

## Decision

Ship execution restrictions and qualification first. Stage the production trust cutover across the gateway and registry, using a separately provisioned verifier for the signed fingerprint list. Gateway deployment owns provisioning of the public verifier and registry release operations owns signing and publication. Assign accountable operators before cutover.

| Option | Consequence |
|---|---|
| Staged execution and trust changes | Independently reviewable execution controls and qualification. The registry and gateway still coordinate the trust cutover. |
| Single coordinated release | One operational window couples loader changes, qualification and trust rollback. |

## Contracts and acceptance

| Task | Boundary and proposed contract | Acceptance evidence |
|---|---|---|
| E1 | `registry/activation.py:load_plugin` keeps its signature. Require admitted development lineage before legacy execution and return `legacy_leg_refuses_published` for published packages. The OTDP loader remains the published execution path. | F1. A published fixture is refused before execution. The documented dev publish-to-load loop succeeds. |
| E2 | `interfaces/app.py:_load_sim_plugin` resolves only fixed in-tree fixtures by registered name. Refuse unregistered names before import with a distinct reason. | F2. A package-sourced fixture is refused and a registered sim fixture loads. |
| E3 | The untrusted trial entry point verifies the effective service hardening at launch. Require the deployed unit's unprivileged identity, read-only filesystem posture and executable-memory restrictions. Report missing protections and refuse execution. | F3. Refusal without required protections and successful run in the protected rehearsal environment. |
| E4 | The deploy permissions record documents plugin-originated outbound traffic as accepted risk while legitimate endpoints are being identified. Operator deploy configuration owns the eventual allowlist under Q18. | F7. Record names the affected traffic, the accepted risk and the allowlist owner and discovery input. |
| E5 | Instrument qualification records require measured dispatch and verification latency under a documented load and protective timing budget. Missing or late measurements fail qualification for new records. Historical records retain their disclosed evidence. | F8. A healthy fixture records the measurements. An over-budget fixture records failure. |
| T1 | Registry publication emits signed, versioned key metadata alongside the index. Scope fingerprints and lifecycle entries to the origin and key role. Verify metadata against an independently provisioned verifier before accepting a registry key. Require monotonic authenticated updates and distinguish verification failure from missing or inactive keys. | F4. A provisioned key absent from approved metadata is refused with a named reason. A listed active key verifies successfully. |
| T2 | Gateway origin verification applies the active key set and recorded cutover. A single authenticated lifecycle record revokes a key across its releases while preserving per-release lifecycle and release history. | F5. Active-key verification succeeds, retired-key-only verification fails after cutover and key revocation takes effect through one record. |
| T3 | Production session construction and origin resolution enforce the production refusal of unsigned development origins. Preserve explicit development mode and document its local trust-root workflow. | F6. Production refuses dev-unsigned origins before use and explicit development mode retains the workflow. |

E1, E2 and E4 can proceed in parallel with separate file ownership. Coordinate E3 and E5 if they share trial entry points. Agree the metadata contract with both repositories before implementing T1. T2 depends on T1. Coordinate T3 with the trust cutover and run the development workflow across E1 and T3.

## Stability boundaries

Keep CR-13 admission semantics and registry standard bytes stable. Preserve entry integrity checks, the OTDP fence and per-release yank. Document the REG-1 amendment and Q16 residuals, including per-plugin isolation, tamper-evident evidence and a plugin-independent safe-state path. Existing unit hardening and qualification evidence describe the interim posture.

## Rollout and rollback

Stage signed metadata and independently provision the verifier before requiring the new policy in production. Rehearse with controlled fixtures and confirm positive and negative acceptance cases before cutover. Keep execution restrictions staged independently. After cutover, recover trust through a newly authenticated forward update that preserves retirements and revocations. If current authenticated policy cannot be restored, suspend affected origin use pending recovery.

Track all eight acceptance checks in implementation review. Keep final acceptance open until #647 records the Q19 re-issue and verdict, then reconcile any resulting requirements with this ADR.

## Reconciliation (2026-11-30, Slice 6 build)

The final paragraph above holds final acceptance open until #647 records the
Q19 re-issue and its verdict, then asks for any resulting requirement to be
reconciled here. That is done below. The Decision, the task table and the
stability boundaries are unchanged.

**The gate is satisfied.** #647 closed as completed on 2026-11-30 at
01:09:19Z. The truncated threat-catalogue entry is re-issued in full in the
design record (PR #662), and the refute verdict is approve (G6, both
reviews consistent). Slice 6 acceptance is no longer gated by it.

**What the re-issued entry requires of this ADR: nothing new.** The entry
is an M6 status-gate variant at the run-build status consult. A superseded
release status can be replayed across a gateway restart, because the
consult's sequence floor is session-scoped and only the admission floor
persists. The entry states its relation to this ADR directly: Slice 6's
trust-root hardening (CR-40, CR-41) strengthens status authenticity and
does not change the floor's persistence scope. That holds in what was
built. `registry/trust.py` decides which key is trusted at provisioning. It
does not touch `device_closures.py`, the consult, or any persisted
sequence floor. No task in the table above gains a requirement from the
entry.

**The residual the entry names stays open, and Slice 6 does not close it.**
A restarted gateway is reachable and accepts the replay of an unexpired
superseded status. This is design work on the consult's floor, not part of
Slice 6. The candidate controls are named in the entry.

**Two findings the build made against this ADR's premises.**

- *The metadata contract was not agreed with both repositories before T1.*
  The ADR requires that agreement first. At build time the registry
  repository carries no fingerprint-list format, no schema and no tooling,
  and its origin root is not minted. There was no counterpart to agree
  with. T1 and T2 are therefore implemented as the gateway's consumer
  contract (`registry/trust.py`), and the format awaits ratification in the
  registry repository. This is an open item before the cutover, not a
  closed one.
- *E5's "historical records retain their disclosed evidence" has no
  subject.* The design record's deferral D11 says Slice 1 made the
  responsiveness field optional in the records schema and that the dogfooded
  entry discloses "not yet mechanized". Neither is in the registry
  repository at build time. The gateway-side record requires the
  measurement for a `pass`
  (`src/benchweave/qualification.py`). Adding the field to the registry's
  records schema is a follow-on there.

**Not attempted here, by the Decision's own staging.** The production
cutover: minting the verifier and origin keys, publishing the list,
provisioning the verifier on gateway hosts, assigning the accountable
operators, and requiring the policy in production. These remain operator
steps and are described in `docs/operator-guide.md` §12.
