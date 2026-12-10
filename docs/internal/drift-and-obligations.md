# Cross-surface obligations, drift risks, and the CI map

BenchWeave has many surfaces that must stay in sync but mostly *aren't* checked
automatically. This is where "you changed X but didn't update Y" bugs live. A reviewer must
walk this list for any PR that touches a synced surface — the review rubric's G5 gate is
the obligation; this file is the detail behind it.

Obligations marked 🪝 are additionally warned about by `.claude/hooks/drift-guard.mjs`, a
PostToolUse hook that fires when Claude Code edits the triggering path. It is a reminder,
not a gate: it warns once per session, stays quiet if you have already touched the
corresponding surface, and never blocks. The unmarked obligations need judgment or a build,
and remain the reviewer's job.

## "If a PR touches X, it must also do Y"

1. **An MCP tool change** (tool set, parameters, output schema) 🪝 → the vendored corpus is
   the authority: `standards/interface/0.1.2/mcp-tools.json` plus any schema it references.
   The gateway pins tool schemas verbatim to the corpus (invariants CON-3), so a gateway
   change and a corpus change cannot land separately — normative standards changes start
   in this repository and sync out to the SDK. If the operation surface moved,
   `operation-catalog.json` moves too.

2. **An API-visible change** 🪝 → `standards/interface/0.1.2/openapi.json` (and
   `interface.schema.json` when the envelope changes). There is no spec linter in CI —
   field-level drift is the reviewer's eye, not a gate.

3. **Plugin/device-visible behavior** (packaging, loading, policy, lifecycle) →
   `docs/device-developer-guide.md`.

4. **Operator-visible behavior** 🪝 (service, config, CI) → `docs/operator-guide.md` and
   `README.md`. **CLI behavior** (`src/benchweave/cli/`) → the CLI reference in the
   operator docs.

5. **The fixture lattice** 🪝 → all four in lockstep: `fixtures/registry/` ↔
   `scripts/registry/build_fixtures.py` ↔ `catalogue.json` ↔ the digest-pinning tests.
   Fixtures without the builder, or a rebuilt lattice without regenerated digests, is
   silent drift. **CI materialises the fixture signing keys from repo secrets**
   (`main.pem`, `originb.pem`) — any test whose outcome depends on those secrets must
   match the workflow's materialisation, and a workflow change gets a cold full-suite run,
   not a warm local one.

6. **Vendored contract bytes** 🪝 → `standards/corpus-manifest.json` byte-pins move with any
   vendored change, and `make check-sdk-standards` (CI `gates` job) must stay green: it
   refuses drift between the main-repo standards, the SDK lock and the vendored tree.
   Pins move via `uv run python -m benchweave.standards repin` (the loop is
   edit → repin → export); hand-splicing digests is not a path.
   A dev head's rows follow the same loop (dev pins are validated like active
   pins); promotion of a head carries the FULL bump obligation set — this row
   plus 7/8/13 — with the dev directory as the copy source and the block/rows/
   directory teardown as part of the bump (GOVERNANCE "The dev stage").
   The manifest's `sdk_compatibility` mirror moves with the SDK lock's
   `compatibility` block — `standards check` refuses drift
   (`sdk_compatibility_drift`, mirror ↔ lock, and `sdk_version_unanchored`,
   lock ↔ the pinned SDK's pyproject; invariants CON-12) — and `matrix --check` is
   checkout-invariant: it renders committed state only (manifest + mirror +
   `pyproject.toml` `[project.urls]` + `.gitmodules`), so fork and
   uninitialised-submodule checkouts render byte-identical upstream bytes.

7. **The `packages/sdk` pointer** → the submodule commit must **exist and be pushed** to
   the SDK remote before the pointer lands here — CI checks out submodules by SHA, so an
   unpushed commit is invisible there and breaks `gates`. **Version-pairing**: a pointer
   advance that moves the SDK's own version pairs the regenerated SDK lock, the moved
   `sdk_compatibility` mirror, and the re-rendered `docs/compatibility-matrix.md` in the
   same landing — the PR #189 shape (`4d7f6bc`: matrix + pointer + manifest + test in one
   merge, closing #187) and the PR #154 shape (`18009ce`, closing #153: pointer + in-tree
   dependents together) — with `make check-sdk-standards` as the mechanical half: it
   anchors the lock's `compatibility.sdk` to the pinned SDK's own pyproject
   (`sdk_version_unanchored`), so a stale lock reds at pointer-advance time.
   **Preview bundle exit (G1e R-5 → executed at SDK 0.7.0, closed at the
   0.7.1 pin):** the frozen `preview_assets` React bundle (`renderer_version`
   0.1.2, inventory at freeze commit
   `085b0ff78e126b5b124b95451d2b08114ae78b71` — recorded at landing) is
   DELETED as of SDK 0.7.0: the SA-PREVIEW exit (dependency 4a — the PRD 11
   standalone host with mock transport, #309) landed, `preview-ui` became the
   `[server]`-extra shim (R-9), and the host suite owns the moved properties
   with recorded lineage — listener rules and the request cap moved VERBATIM
   into `benchweave_sdk_server.security` (tests/server/test_security.py: "moved
   verbatim from the dying benchweave_sdk.preview_server at 0.7.0"), asset
   inventory/tamper refusal into tests/server/test_assets.py, traversal into
   tests/server/test_web.py. `renderer_version` reports the emitter's own
   version since 0.7.0 (#308); the release notes' BREAKING footer names the
   command-surface change, the `[server]` requirement, and textual's removal
   (feat/issue308-sdk-shim, released v0.7.0/v0.7.1; the pin's tag deref is
   c6298ad). The gateway-side main-side detectors that matched the bundle
   (tests/sdk/test_preview_server.py, the preview arms of
   test_cli_frameworks.py, the packaging inventory asserts) were retired or
   re-pointed in the same pairing. **Mount freshness (#347 WS1, re-mechanized by #408 S2):**
   the `sdk-drift` CI job holds the gitlink to the DECLARED pin in
   `.gitmodules` (`submodule.packages/sdk.pin` — a `vX.Y.Z` tag or a 40-hex
   SHA; `scripts/check_sdk_submodule_drift.py`; exit 1 when pin and gitlink
   disagree — the same-commit rule is enforced at every ref the lane
   OBSERVES: CI sees pushed refs, so an intermediate commit of a split
   train is unobserved until pushed (the self-referential fast-lane arm
   extends observation to every local suite run), 2 indeterminate — fail
   closed).
   The OLD latest-tag-exact-equality gate reddened every legitimate
   branch-tip gitlink; the declared pin carries the freshness signal as an
   annotation (a trailing pin is green with `::warning::` — the family-doc
   walk row reads it, never a machine gate).

8. **The adapter protocol surface** 🪝 (the SDK protocol
   `packages/sdk/src/benchweave_sdk/interfaces.py` ↔ the gateway mirror
   `src/benchweave/host/otdp_bridge.py` ↔ the descriptor schema's
   `$defs.adapter.api_version` const; `standards/standards-manifest.json` selects the
   active versions the identity block derives from, and
   `packages/sdk/src/benchweave_sdk/__init__.py` carries the SDK-side
   `ADAPTER_API_VERSION` constant) → the full bump touch-set moves in the same change:
   the agreement test (`tests/sdk/test_adapter_agreement.py`), the corpus identity
   declaration (`standards/corpus-manifest.json` `identity.*`), the manifest
   versions when a standard bumps, the descriptor schema const, both SDK files, and
   the orphan identity literal in `tests/contract/test_baseline.py`
   (`test_manifest_identity_pins_admitted_versions`). `make check-sdk-standards`
   carries the identity-vs-schema/manifest derivation checks; the agreement test
   carries the protocol shape (invariants CON-8/REG-4). The SDK-tree mirror family
   has a second gate: the descriptor-semantics census
   (`tests/sdk/test_descriptor_equivalence.py`) pins the gateway's S01/S02 mirrors
   equivalent to the SDK checker over the in-tree corpus (CON-10) — a semantics
   bump on either side surfaces there. Since #217 (slice 3) the census also sweeps
   the SERVED set (both lanes per-pin; the 28-cell matrix stays ACTIVE-version) and
   pins the disclosed 0.1.2 prefix-split cell (SDK `version_not_served:` fold vs the
   gateway's ack gate).

9. **`deploy/` templates** 🪝 → the `systemd` CI job renders the template and
   `systemd-analyze verify`s it against rehearsed preconditions (dedicated user, one
   writable data dir, env file). Issue #422 inc3 added a second render leg to the same
   rehearsal: `setup` a real fresh uncommissioned store, render through
   `benchweave service install --unit-output` itself, and verify THAT unit — the
   derived-`TimeoutStopSec` code path (commissioned max + 30 s, else the manager
   default with the disclosed comment) must emit a unit the verifier accepts, not only
   a hand-sedded template. The `{{`-absence assertion in `tests/cli/test_serve.py`
   catches placeholder misses that `systemd-analyze verify` tolerates — the CI job's own
   comment says do not simplify that test away; the two catch complementary failure modes.
   **The launchd template (`deploy/launchd/com.benchweave.gateway.plist.template`, same
   increment) has no lint**: its `{{DATA_DIR}}` and `{{TIMEOUT_NOTE}}` placeholders have
   no verifier in any lane, and `service install` renders the plist only on darwin
   (`sys.platform` gate — explicit `--plist-output` included), so the ubuntu CI lanes
   never exercise it. The macOS analogue candidate is `plutil -lint` over the rendered
   plist (syntax only — it cannot judge the mapping-limit comments the template writes
   in lieu of enforcement). Status: DEFERRED, condition = a macOS rehearsal lane in CI
   (the same platform boundary the unit's behavioural verification has); until then the
   plist render path is macOS-operator-verified only.

10. **A dependency change** 🪝 → `pyproject.toml` and `uv.lock` together, CI in the same
    change when the dependency changes what CI must install or materialise.

11. **Key/secret handling** → the security-posture docs must track the real key paths and
    secret names (the reviewer's G0 secret scan catches leaks; this catches drift between
    the posture text and the posture). Issue #422 inc3's supervision file family
    (`<dir>.pid`/`.stop`/`.log`/`.supervision.jsonl`) carries pids, run ids, paths,
    timestamps and outcome words ONLY — never a secret, token, or credential; the ONE
    documented credential-carrying exception anywhere in the family's orbit is the SDK
    started-mode token file (its own repo's twin, beside its bindings document — the
    `_deliver_operator_action_token` precedent; `logs` never displays it).

12. **The UI/preview renderer surface** (the Python renderer package, the
    pattern library, the ported proofs, and the served wire document) → the
    normative surface for plugin-visible rendering behavior is
    `docs/internal/ui-contract.md` (issue #242: renderer-neutral contract;
    tokens, severity model, safety definitions, component rows); its gates
    are the `benchweave-ui-html` contract harness (`packages/ui-html` — the
    pytest11 collector; pin layer = parse integrity per pinned table, row
    layer = canonical-artifact requirement per parsed row), LIVE in the
    default root-suite run since G1e (`testpaths` carries the contract
    beside `tests/`, enforced by the default-run pin in
    `tests/ui_html/test_harness.py`) — a contract-table edit lands with its
    pins in the same change. `docs/internal/ui-styleguide.md` is
    implementation guidance for the Jinja/HTMX renderer, not the authority.
    The pattern library (static export, docs-site staging at build, the
    browser lane's axe/screenshot set) carries component behaviour beside
    the harness rows; the ported proofs live in `tests/ui_html/` (the
    series-colour proofs, token/CSS pins, threshold constants, lane
    reduction, the staleness predicate) and the composition state-machine
    proofs (`tests/ui_html/test_compositions.py` +
    `test_compositions_mutations.py` — the §B/§C rule rows' transition,
    fire-attempt and refusal drivers) pin the behavioural rules the same
    way. Plugin-visible rendering behavior →
    `docs/device-developer-guide.md` (presentation section, unchanged);
    component behavior → the harness rows + the pattern-library pages (the
    Storybook reference is gone). The wire shape:
    `standards/plugin-ui-preview/<active>/preview-document.schema.json`,
    conformance-tested from the **Python emitter only** (the TS decoder
    half was deleted with `ui/` at G1e). The vendored-asset inventory +
    serve-time verification (UR-10) is the package's
    `benchweave_ui_html.assets.verify_vendored_assets()` plus the host-call
    documentation (a host verifies the inventory before serving the assets).
    **The gateway-side wiring LANDED with G2a (issue #303, 2026-10-03):**
    `create_app` verifies the inventory at composition and refuses to
    compose the UI on any drift, naming the asset (pinned by
    tests/interfaces_ui — the §7-I arms); the row's "wiring lands with
    G2" clause is closed. Motion into consuming hosts is pin-mediated
    (issue #309, PRD 12 Q5): the standalone host consumes the published
    wheel at an exact pin in the SDK's `benchweave-sdk[server]` extra,
    so a `benchweave-ui-html` release must be followed by an SDK pin
    bump — a contract change reaches the host through a package release
    and a pin bump in the SDK repository, never through a copied
    template; the SDK pin is this surface's named motion surface (the
    first release past the founding 0.1.0 pin exercises the row, #309
    D-B5). The pin's freshness is machine-watched by the SDK repository's
    `ui-html-pin-freshness` lane (issue #294, 2026-10-04: push-to-main +
    weekly; WARN when the pin trails the index — it advances deliberately
    per train — and red on an inability to determine or a pin that names a release the index does not serve), so a release
    the pin has not yet followed surfaces as a weekly warning, never
    silence.

13. **The machine-written validation-report family** → a change to a family suite's
    corpus or checks reruns that suite's writer in the same change:
    `uv run python scripts/architecture/check_<suite>.py --write-report` for
    devices/registry/execution/interface (reports land in the manifest-active version
    dirs) and closure (its corpus is the `docs/acceptance` review set — content changes
    there rerun its writer into `docs/acceptance/validation-report.md`); the
    `docs/README.md` rows linking the four standards-tree reports move with the counts.
    The pin tests (`test_validation_report_matches_live_run` and the tamper arms in
    `tests/contracts/test_architecture.py`) are the mechanical half — they byte-compare
    each committed report to a fresh sorted render of a live run and tie the README
    counts to the live counts (invariants CON-11). Superseded versions' reports are
    frozen historical evidence and are not regenerated; plugin-ui's reports are train
    records, not family members.

14. **An agent tool-grant or model-pin change** (`.claude/agents/*.md`
    `tools:`/`disallowedTools:`/`model:` frontmatter) → re-extract every sibling agent's
    frontmatter and diff the effective grant sets, so any exception is visible against the
    standing posture; document the exception in the agent's own file (prose, not
    frontmatter alone — the frontmatter says what is granted, the prose says what enforces
    it); name the reference set (issue #74's deliberate exclusions) in the commit message;
    keep the frontmatter serialization consistent across every agent file (comma-separated
    scalar lists, not JSON arrays; eight files at #519 — this row's earlier "seven" was
    stale). A `model:` change re-diffs every agent file's pin the same way (#519: the repo
    declares model pins, never vendors — `tests/contract/test_agent_model_pins.py` pins
    the declaration completeness). Second surface arrival here in as many days (#110, then
    #112) — the row lands per obligation 12's own principle.

15. **The transport-provider lane** (OTDP 0.2.2's provider declaration: corpus schema
    and prose in this repository, offline conformance in `packages/sdk`, gateway
    admission/grant landed increment 3 — gateway issue #147's implementation lane) → the
    increment-2/3 pairing constraint (the #147 design record's AR-6 route): an SDK
    provider sync proves the descriptor lane only — the gateway's admission seam is a
    separate increment, and a corpus change that lands after the SDK synced CANNOT
    re-vendor same-version (`standards_version_required` refuses it; measured on the
    #147 fold) — the heal is a version-incrementing PATCH after the bump-window floor,
    never a same-version byte swap; `tests/sdk/test_descriptor_equivalence.py`
    is the agreement surface that must stay green across the pair. The designed carrier
    of the constraint is the SDK lock's `compatibility.notes` field, filled on the
    SDK's `fix/147-fold-sync` train (the sync writer now preserves the field
    verbatim — SDK STD-6, gateway #170 — so a fill no longer needs to ride a
    sync commit; hand-edit remains the only writer).

16. **The `transport-settings.json` surface** (issue #147 increment 3:
    `src/benchweave/control/provider_settings.py`, consumed by
    `admit_documents`/bootstrap and the `build_capture_services` grant gate) → the
    schema is gateway source, NOT corpus (provider instances are deliberately versioned
    elsewhere); it stays IDENTITY-ONLY by schema, not policy — `additionalProperties:
    false` throughout and every string pattern-constrained except the settings-relative
    document name, which carries the package-relative path rules. Any request for an
    endpoint/secret/credential field is refused and routed to the deferred
    execution-standard commissioning shape (the increment-3 design record's deferral 2;
    reopen trigger: the first provider implementation) — an endpoint field would put
    extension-contract §6's no-direct-access sentence one schema-edit away from false.
    Promotion into the commissioning shape (pinned, expiring with the commissioning) is
    the same deferred row's. **Reopen trigger fired 2026-10-28 (issue #568, the
    gateway provider-runtime design record §1.3):** the endpoint surface arrived as
    the sibling operator document `provider-connections.json` (same carrier class,
    one scope narrower — identity-only by its own schema, `serial` REQUIRED), NOT as
    a settings-schema edit; the settings schema stays byte-untouched. The
    commissioning-shape promotion sentence stands — the record names its reopen
    trigger (the next execution-standard head-opening train) and its mechanical
    signal (the first operator having to re-state one USB identity in two
    commissioning-adjacent documents).

17. **The hand-carried reserved-seven transfer kinds** (the gateway mirror's
    `_RESERVED_TRANSFER_KINDS` in `src/benchweave/control/documents.py`; the SDK's
    twin in `packages/sdk/src/benchweave_sdk/validation.py`) → both frozensets are
    prose-carried (the vendored runtime schema does not enumerate transaction kinds,
    transport-providers §3 does) and each side carries its own spelling test
    (`tests/control/test_documents_provider.py`;
    `packages/sdk/tests/test_transport_providers.py`) pinned from the corpus text — a
    silent shrink of either set fails its own lane. Extends the #147 record's
    deferral-8 posture to both sides; the derivation-vectors-style census fixture
    (one corpus document feeding both checkers) stays the deferred fix shape when the
    §8.1 generic table grows. The §8.1 stream-trio field sets join the same
    hand-carried twin family since issue #568 (`provider_runtime.STREAM_FIELDS`
    ↔ the SDK's `serial._FIELDS`) with their own spelling test
    (`tests/unit/test_provider_runtime.py`'s stream-trio arm).

18. **The version-bearing-surface inventory** (issue #188's requested row;
    invariants CON-13) → every surface that declares a corpus or SDK version,
    and its motion mechanism under a bump:
    (a) `standards/standards-manifest.json` — the authority; it moves with the
    bump itself;
    (b) `docs/compatibility-matrix.md` — derived; `matrix --check` (CON-12);
    (c) `docs/README.md` validation-report rows — derived paths; the family
    pin tests catch a forgotten row (obligation 13);
    (d) the website version stamps — derived at assembly with ZERO bump
    motion: `website/index.html` carries `{{stg-*}}` tokens at its claim
    sites, the hygiene pin (`tests/contract/test_website_stamps.py`) refuses
    a three-component literal anywhere in the class-11 source set (the
    `website/` tree plus `index.qmd`), and a NEW claim-site gets a token plus
    map coverage, never a literal (CON-13; two-component prose claims remain
    outside the pattern — issue #188 design deferral 5);
    (e) the adapter-identity touch-set — hand-carried, in-arc (obligation 8);
    the gateway-side members of this set are inside the gated gateway scope
    and the SDK-side members inside the sdk scope, so a literal ADDED in
    either fails the zero gate in CI (#221) — the in-arc sweep remains the
    motion mechanism for the surviving declaration rows;
    (f) `verify_tree`'s frozen-version corpus probe
    (`standards/otdp/0.2.0/otdp-runtime.schema.json`) — copy-never-move keeps
    it permanently resolvable and it claims nothing about "active" (issue
    #188 design deferral 2);
    (g) plugin contract locks — `plugins/fnirsi/dps150/contracts/lock.json`
    declares `otdp_version` (and its corpus `directory`); motion: relock via
    `uv run python -m benchweave.standards pin` in the bump arc, against the
    corpus the bump admits (#216, lock v2: the `standards` rows re-derive
    from corpus rows; the legacy otdp projection — `directory`,
    `otdp_version`, `adapter_api_version`, the file map — moves with the
    resolved otdp row and only with it). Revision motion is explicit
    (#216 fold F4): same-version digest-value motion in the map requires
    `pin --revision <sha>` — the recorded revision must carry the bytes the
    map digests (the revision-scissors invariant; the map itself is an
    allowlist — corpus-rowed ∪ prior-mapped, fold F3). The lock is JSON
    data outside the counter's executable scopes (#221), but the plugin's
    DESCRIPTOR declarations are inside the gated plugins scope as
    registered authored data (the register row names them);
    (h) live authority pointers that name one versioned path as THE
    authority — obligations 1-2 above (`standards/interface/0.1.2/…`) and
    the `drift-guard.mjs` hook advice text that repeats them; motion: those
    obligations' in-arc sweeps (an interface bump re-points them); these
    are PROSE pointers in this doc, inside the docs scope's excluded
    internal set (#221) — their motion stays the in-arc sweep;
    (i) the additional frozen corpus probes — invariants CON-5's
    `interface/0.1.0/interface-contract.md` pin, the parity-tests bullet in
    this file's testing-conventions section, and CLAUDE.md's core-principle
    reference to the same contract; motion: copy-never-move keeps them
    resolving, and they claim nothing about "active" — the same class as
    (f), not swept; this doc's own probe text sits inside the docs scope's
    excluded internal set (#221);
    (j) `index.qmd` prose — three-component literals are refused by the
    hygiene pin (see (d)); the residual two-component claim (`Architecture
    v1.5` link text) moves by in-arc sweep (design deferral 5);
    (k) guide and test-docstring corpus pointers — the remaining
    `../standards/otdp/<version>/` links in `docs/device-developer-guide.md`
    (the descriptor-checklist pair was re-pointed at the active 0.2.2 in the
    #188 fold) and `tests/contract/test_dps150_lock.py`'s docstring naming
    the locked directory; motion: in-arc sweep;
    (l) corpus-manifest row paths — every `standards/corpus-manifest.json`
    row's `path`/`source` names a versioned directory; motion: obligation 6 /
    CON-7 (rows move with the bump's corpus edit, digests via `repin`).
    (m) the docs baseline lines — the multi-standard version sentences in
    `docs/device-developer-guide.md` (the **Baseline:** line),
    `docs/ai-device-reviewer.md` (the review-baseline paragraph),
    `docs/development.md` (Documentation baseline) and
    `docs/smart-test-gateway-architecture-v1.5.md` (§21 Consolidated baseline):
    prose version claims naming OTDP/registry/execution/interface versions;
    motion: in-arc sweep at the bump of ANY standard a line names (the #176
    final fold swept all four to execution 0.2.0 / OTDP 0.2.2 after the
    promotion left them stale); mechanically these lines now sit inside the
    docs scope's committed snapshot ratchet (#221 — a NEW literal refuses;
    an edit to an EXISTING literal's count refreshes only via the explicit
    `--refresh-docs-baseline`, whose diff is the review surface — the
    in-arc sweep is still the motion, the ratchet is its tripwire).
    Since #459 the TRUTH half is mechanical too: the docs claim register in
    `scripts/standards/train_preflight.py` (24 rows at the fold landing:
    the 18 founding rows over the four baseline sentences above plus
    `docs/develop-your-device.md`'s "is active" / "remains served" pair —
    the 9b879cf8 site, where a correctly-pinned snapshot sat over a FALSE
    active claim for a full train cycle — grown by the governor's H1
    condition to cover the guide's versions-and-identity row and the
    architecture doc's D11 row; the architecture doc's two stale
    "Version 0.2.2 is active" sentences (:17, :279) were swept in the
    same arc) derives every row's expectation from
    `standards/standards-manifest.json` (the active version; the
    dependency-policy retained set; the entry status) and refuses
    `docs_claim_stale:` / `docs_claim_anchor_lost:` /
    `docs_claim_anchor_ambiguous:` / `docs_claim_status_nonstable:` —
    riding `gates` as `tests/standards/test_docs_claims.py` (subprocess
    `--claims-only`, exit 0). The snapshot ratchet pins motion, the
    register pins truth; the in-arc sweep remains the fix for both;
    (n) `docs/project-index.md` — the standards-links block names each
    standard's versioned path (found stale at plugin-ui 0.2.0 in the #244
    governor review — a bump WIDENS the stale surface to every standard it
    bumps, so the #244 train staled both plugin-ui and plugin-ui-preview
    lines against GOVERNANCE's in-arc rule; the finding's core was this
    surface's omission from the walked obligations); motion: in-arc sweep
    at EVERY standard the bump touches, with the #221 snapshot refresh
    (`--refresh-docs-baseline`, diff = the review surface) — the ratchet
    pins per-value counts, so an in-place version swap is still a visible
    refresh, never silent.
    Closing clause: a new version-bearing literal anywhere is a defect —
    make it a derived surface or register it here with its motion mechanism.
    Enforcement (issue #221, #203 slice 7): "here" is mechanically the
    counting script's REGISTER (`scripts/standards/count_version_literals.py`,
    zero-mode) — each entry carries a reason and an `expected_sites` count,
    and a new literal inside a registered file fails the gate until the row
    is edited (a visible editorial diff). A literal registered anywhere
    OTHER than that register is an off-register defect, review-visible by
    this clause.
19. **Skills shared with the SDK repo** (`.claude/skills/increment/`,
    `panel/` — the intersection of the two repos' skill dirs) → a change to
    a shared skill's clauses re-syncs the SDK copy's shared clauses in the
    same work: SDK-side copy commit → push → SDK PR, plus the main-side
    skill-file commit (skill copies are independent files in two repos —
    AGENTS.md's submodule discipline governs `packages/sdk` only, and any
    pointer advance rides a train of its own); loop prose that is
    deliberately gateway-specific does not sync (issue #99's design §6).

20. **The executable-version-literal zero gate** (issue #203 slice 1, A4;
    zero-mode since slice 7, issue #221):
    `scripts/standards/count_version_literals.py` is the gate's counter —
    AST-based, reproducible. Slice 1 ran it in ratchet mode (a committed
    12-site ceiling at merge base `403c061`); slice 7 flipped it to
    ZERO-MODE: per scope (gateway / plugins / sdk / docs-ratchet), the
    count of literals OUTSIDE the register is 0 and every register row's
    `expected_sites` holds exactly (authored-data rows pin the literal
    VALUES too — a semantics-changing substitution fails at unchanged
    cardinality; the contracts.py twins stay digest-pinned whole). The
    docs scope is an EXACT-CONTENT bound against the committed snapshot
    (`scripts/standards/docs-literal-baseline.json`): growth AND shrinkage
    refuse, the scanned-file census is checked in-gate, and only an
    explicit `--refresh-docs-baseline` (its diff the review surface) moves
    the bound. It runs in the device-plugins lane (`--scope plugins,docs`)
    and through the pytest suite over the real trees (`test_zero_literal_gate`
    — every scope, plus the sdk scope whenever the submodule is present);
    `make check-sdk-standards` carries the SDK-SYNC lane's own sdk-scope
    gate at the submodule pin (scope-explicit since the #221 fold — a bare
    default-scope invocation refuses `sdk_tree_absent:` in submodule-absent
    worktrees); the SDK repo carries the twin counter and its own CI step.
    A planted literal in any registered scope fails CI (the G2 plant
    branches carry the wire-level proof); a literal inside a REGISTERED
    file fails the row's expectation until the register is edited — a
    visible editorial diff.
    **Assembly clause (issue #269, row 1; residual regenerated by the
    fold wave, row 3):** the matcher folds CONSTANT-ONLY assembly and
    refuses the folded result under `ASM-A`/`ASM-BARE`. The fold
    allowlist is exactly: `Constant`; `JoinedStr` whose `FormattedValue`s
    carry no conversion and no format-spec; `BinOp` `+` (str+str), `*`
    (str×int), `%` (folded string left side); `List`/`Tuple` displays;
    `.join` over one literal list/tuple of str; `.format` with positional
    args only (no kwargs, no format-spec or conversion in the template);
    `.decode()` with no arguments; `chr(i)`/`str(x)` with one argument,
    unshadowed at module level. EVERY OTHER input class is a DOCUMENTED
    MISS, named: format-specs and conversions; `.format` kwargs;
    `%`-with-dict; `decode` with argument(s); conditional-expression
    arms; starred format arguments; `os.path.join` and every other
    stdlib string constructor (D-3); folds bounded out by the caps (fold
    depth > 24, folded length > 4096 — a bounded-out fold is
    indistinguishable from dynamic assembly, the same disclosure); and
    dynamic input — variable, parameter, function result, comprehension,
    data/env/config reads — where catching needs taint tracking,
    deliberately not attempted (D-1). The
    `chr`/`str` shadow prepass sees module-level bindings only (a
    function-local shadow is a named residual). The battery pins BOTH
    sides: `tests/standards/assembly_shapes.py` carries the twelve caught
    shapes, the documented-miss shapes (must pass), and the boundary
    table (24 chained BinOps fold, 25 bounded out; a 4096-char fold is
    caught, 4097 bounded out) — the next evasion probe extends the file.
    **Scripts scope (row 2):** `scripts/` is a fifth gated tree — the adc
    control's two pins DERIVED from the committed policy block
    (`adc_policy_absent:`/`adc_yank_not_unique:`/`adc_yank_is_active:`
    refusals — the yanked == active shape is REFUSED, it would make the
    anti-gaming warning checks vacuous; `adc_policy_unreadable:` wraps
    malformed authorities), the docs site's runtime-schema path DERIVED
    from the active otdp family, and twenty authored fixture/self-test
    values REGISTERED with value pins across seven rows; the counter
    self-exempts (`SCRIPTS_EXCLUDED_FILES`, whole-file — a plant in its
    non-shared region is review-lane-borne, named residual). **Membership
    rules (row 3):** plugins gate any `.py` under `plugins/` with no
    `tests/` component (flat plugins; census 15; a distributed
    `tests`-subpackage stays excluded — named residual), and environments
    are detected BY MARKER AND LAYOUT — a directory is a Python
    environment iff it carries `pyvenv.cfg` AS A FILE and environment
    structure (`bin/` or `lib/python*/`; the layout conjunct is the
    fold-wave truth re-check: a planted marker without layout does NOT
    exempt a tree) (`node_modules`/`site-packages` stay name-based: no
    marker exists, named residual; a deleted marker fails the gate
    loudly, never silently). **Denominator boundary (fold row 13, as
    shrunk):** the gated trees are gateway `src/benchweave/`, the SDK's
    `src/benchweave_sdk/`, in-tree plugins, `docs/` (ratchet), and
    `scripts/`. `tests/` and `.github/` are OUTSIDE the gates (tests
    carry legitimate fixture literals; assembly there equally so) —
    named so the denominators cannot silently move. Per-scope scanned
    censuses are pinned (plugins 15, sdk 19, scripts 18, docs 31; the
    gateway floor 93) — a denominator move is a visible same-commit diff
    (numbers read from the gate's own pins in
    `tests/standards/test_zero_literal_gate.py`, which returns to main's
    bytes with the #224 pivot: the scripts census is 17 again —
    `scripts/website/` held three .py files at the pre-pivot slice and now
    holds zero, the directory itself deleted; the census is stated from
    the gate's own pin, never hand-counted).

21. **The dependency-policy block and the carried set** (issue #215, parent
    #203 slice 1): `standards/standards-manifest.json`'s `dependency_policy`
    block is the one committed authority for per-standard ranges, yanks and
    retired identifiers. If a PR touches it, all four surfaces move together
    in one arc: the manifest block ↔ the exported bundle
    (`dependency_policy` rides verbatim; one entry per CARRIED (id, version)
    — yanked versions ride marked) ↔ the SDK lock's carried rows and mirrored
    block ↔ the SDK's vendored tree (`make sync-sdk-standards`; land lock +
    pointer together). Drift refuses by name (`served_set_drift:`,
    `policy_mirror_drift:` in `benchweave.standards check`); the SDK-side
    load path carries the discipline inward — every served document is
    digest-checked against its lock row (`vendored_digest_mismatch:`,
    issue #215 fix F1); and the gateway-side export/check path compares
    every carried version's corpus rows against their corpus pins
    (`corpus_pin_mismatch:`, #215 fold-wave F-B — superseded versions are
    digest-frozen, and a tampered non-active carried version no longer
    exports clean). The SDK-side check lane additionally cross-checks the
    lock's OWN rows against the mirrored policy block — a yank-marker flip
    on a lock row, a retired-but-carried row, an out-of-range row or a
    yanked active marker refuses `marker_mirror_drift:` (issue #288 M5), so
    lock-internal drift fails `sync-standards --check` offline, not only at
    the next gateway-side comparison. Range changes are coordinator
    decisions (VR-43) and
    require a linked ruling reference in the PR body
    (`policy_change_unruled:` is DEFERRED as D10 — the `pr-template` job now
    reads PR bodies, so a harness exists, but a ruling-reference check has not
    been built; the governor lane reviews every `standards/` touch meanwhile.
    This slice's PR amends this row's original "landing with slice 2's agreement
    lane" sentence — the
    owner's merge is the blessing). Slice 2 (#216) adds the resolver
    surface: `standards/cross-constraints.json` (governance data beside the
    two manifests, no corpus rows, root-scoped exemption in repin and the
    baseline walks) ↔ its loader in `src/benchweave/standards/dependency.py`
    ↔ resolve-time pairwise enforcement, with slice 3's bench admission
    consuming the same loader (LANDED, #217: `control/documents.py`
    `_check_cross_constraints`, pairwise per device against the bench's
    execution version, `cross_constraint_violation:`); rows require citable evidence, and the
    package carriers are `contracts/constraints.json` (authored) ↔
    `contracts/lock.json` (generated, verified by `pin --locked` and check's
    `plugin_lock_drift:` lane). The yanked 0.2.1 and the retired identifiers
    enumerated from `ea70c6a5^` are the founding entries. A YANKED entry must
    name a retained in-range version — bytes have to exist for a
    yanked-but-conforming pin to validate against
    (`policy_entry_unresolved:`); a RETIRED entry must name NO retained
    directory and never the active version (`policy_retired_active:` /
    `policy_status_conflict:`) — retired means "used and dead", so a retired
    identifier naming no retained directory is the CORRECT seed state, not a
    refusal (the earlier inversion here is corrected by #215 fold row 10).
    Registration append (issue #288, the fold's own NIT-2 gap class): the
    loader family's bound-shape refusal `constraint_bounds_reversed:` —
    `dependency.py` `parse_interval` and `manifest.py` `_parse_range` refuse
    an equal or inverted bound pair at parse time, naming the pair, in both
    the constraints loader and the policy loader — is registered here,
    closing the gap its loader-family siblings (`cross_constraint_violation:`,
    `policy_entry_unresolved:`, `policy_retired_active:`/`policy_status_conflict:`
    above) never had; and `marker_mirror_drift:` (the SDK-side sentence
    above) is registered with CON-4's stability posture — the prefix has NO
    gateway emitter by design §4's conscious choice (issue #288 M5 is
    SDK-side only; the gateway lane never synthesizes it), so this doc is
    its registration home.

22. **The counter twins** (issue #221, obligation-19 shape): the gateway's
    `scripts/standards/count_version_literals.py` and the SDK repo's
    `scripts/count_version_literals.py` are one definition in two
    repositories — the gateway copy is the authority, the SDK twin scopes
    it to `src/benchweave_sdk/` with the SDK register rows. A change to
    EITHER copy's definition block or register SEMANTICS re-syncs the
    other in the same work (the register ROWS themselves are per-repo
    data and move independently); the SDK PR body notes the sync when it
    rides a definition change. The pairing is the A6 two-sided gate: an
    SDK-only literal fails the SDK lane immediately and the gateway lane
    at the next pointer bump. The shared DEFINITION block is marked in
    both counters (`>>> BEGIN/END SHARED COUNTER REGION`) and pinned
    BYTE-IDENTICAL by the gateway's parity test (issue #269 §4 — the
    digest-identity shape of the contracts.py pin; a one-character
    mutation arm proves detection): SDK-side definition drift fails
    gateway CI at the next pointer bump, with this row remaining the
    human-level sync duty.
23. **The bridge verb set and the CLI command surfaces** (the `supported` dispatch table and
    module docstring in `src/benchweave/host/otdp_bridge.py`; the Click tree under
    `src/benchweave/cli/`; the argparse family in `src/benchweave/standards/__main__.py`) 🪝 →
    a change to any of those sets sweeps every prose surface that names them, in the same
    change. Bridge-status sentences state **remaining scope only, never a verb enumeration**
    — the #317 doctrine (refute F1/F2): a verb list in prose is a set claim with no
    mechanical pin, and a "remaining scope is" sentence is a set claim by complement that
    must be re-derived from the mechanism — the bridge's dispatch table, the services the
    host wires into it, and the open tracker items. The docstring's gap list is a derived
    surface this row also sweeps: it went stale once (#146's dataset-services landing, left
    unmirrored) and its false sentence shipped to two prose mirrors — the #319 refute.
    The surfaces: `website/index.html`'s home-page sentence and `docs/device-developer-guide.md`'s
    status/simulator paragraphs (kept byte-mirrored where both carry the same claim); the CLI
    command sets in `docs/operator-guide.md` §10 (BOTH tables), the website's CLI-reference
    card, and the docs site's generated standards-CLI page — that page regenerates at build
    from `python -m benchweave.standards --help` (`scripts/assemble_docs_site.py`;
    `verify_tree` pins its presence) and `tests/contract/test_docs_site_standards_cli.py`
    pins its verb set, so a verb add/remove reddens the pin: that red is the tripwire doing
    its job, not noise. The dispatch-table/CLI diff is the trigger; docs-only refactors of
    these sentences are not.

24. **The pattern library's package-relative assets** (issue #300 G1d; UR-06/UR-13;
    re-pointed at G1e) → the export reads THREE inputs: the token CSS — the
    package's vendored assets since G1e
    (`packages/ui-html/src/benchweave_ui_html/assets/`, via
    `artifacts.TOKENS_CSS`/`THEMES_CSS`/`GLOBALS_CSS`; byte-pinned by the
    UR-10 inventory, the re-point the G1d design record §1.3 named), the
    contract itself (`docs/internal/ui-contract.md` — the library pages
    derive their §B.1/§C.2/§C.3/§D.1 content from its parsed cells,
    row-as-data), and the staleness predicate — whose semantic reference is
    `packages/ui-html/.../staleness.py` itself since G1e (the React
    `staleness.ts` it was ported from is deleted; documentation-level only
    either way). The export refuses loudly when any input is absent
    (`PatternExportRefused`, pinned by `tests/ui_html/test_patterns.py`),
    so a missing input cannot lose the library silently — it reds. The
    generated tree is NEVER committed: a tracked `patterns/` dir at the
    repository root refuses (the repo-side guard in the same test file),
    and the docs site stages the export at build time.

25. **The pattern library is never served by production** (issue #300 G1d;
    the G2 half the G1d design record §1.3 discloses) → the package ships
    render functions and a static-file writer ONLY — there is no app/ASGI/
    route object to mount, so a production mount is not a code path away.
    Honest limit: this cannot STOP a future host from choosing to serve the
    generated HTML; the enforcement is G2's GW-04 routing test.
    **LANDED with G2a (issue #303, 2026-10-03):** tests/interfaces_ui pins
    that no `/ui/patterns*` path resolves (the UI's own 404 shape, never
    the library); the row is closed for the gateway host.

26. **The real UI's component-CSS obligations died with `ui/` and are
    inherited by the G2/G3 host design** (issue #300 G1d fold F2, extended
    at G1e) → the pattern pages inline only the token CSS, so interactive
    controls render at browser-default metrics — some below WCAG 2.2's 24px
    target-size minimum; the PAGE's own inlined CSS carries the minimum as
    a layered pair (globals.css's `button { font: inherit }` at the 16px
    root — measured 24px buttons — plus the chrome rule `.bw-pattern
    button, … { min-height: 24px }` in `pattern-page.j2`), and the browser
    lane's strip machine check proves the pair: one layer stripped stays
    clean, both stripped reds `target-size`. The REAL UI's target sizes
    rode `ui/src/components/**/*.css` — which G1e deleted: the G2/G3 host
    design inherits the obligation that its component CSS (or the host's
    own chrome) provides the minimum, or the real UI regresses what the
    export proves. The G1b reading-tile CSS structure pins
    (`tests/ui_html/test_reading_tile_css_pins.py`, G1b record §1.4) died
    with the same deletion — retired at G1e, per the G1b record's own
    "dies with `ui/` unless re-pointed" ruling, because no live renderer
    consumes that file (the pattern library inlines token CSS only; the
    hosts design their own component CSS). Their substance transfers here
    the same way: the G2/G3 host CSS inherits no-glow on normal/limiting
    readings (§B.2 SR-B2, §B.3 — the limiting block declares no box-shadow)
    and the limiting border being exactly `var(--bw-limiting)`; the HTML
    shape of the reading tile stays enforced by the §E.1/§B.3 harness rows.
    Named here so the deletion cannot lose them silently.

27. **The publishing-lane surfaces** (issue #223 slice 1, design
    `docs/implementation-planning/10-contributor-publishing-design.md`): the
    registry repository of record (`benchweave-registry`) owns the records
    tree, its schema, the lane rules, the checklist and the signed releases —
    its own CI runs the records-validity gate and the admission replay at the
    committed `gateway-ref` pin (the pin advances deliberately per train; the
    drift job warns when gateway main passes it). Cross-repo sync obligations:
    a registry-standard bump repins here then syncs the SDK lock and vendored
    tree via `make sync-sdk-standards` (obligation 6's loop); the artefact
    enumeration is three-way pinned (publishing guide ↔ SDK
    `REQUIRED_COMPONENTS` ↔ records-schema enum) by the registry repo's
    `check_enumeration.py` over the gateway checkout at the pin; the DPS-150
    dogfooded release's records live in the registry repository, never in this
    tree. `scripts/registry/sign_release.py` here is the only lane signer, and
    the lane key never enters any CI (CR-12). Slice 4 of the registry train
    (issue #226) added the run-build status consult to this lane's surfaces:
    `commissioned_device_closure` consults every closure release's served
    status (fail-closed `closure_status_*` refusals at run-build;
    append-once operator advisory records under `<work_root>/advisories/`, a
    lane-local record format with no standard schema), cached per session
    under the staleness bound `_STATUS_CONSULT_BOUND_NS` = 300 s
    (`device_closures.py`). The bound's NFR-S2 denominator statement lives
    in TWO places that must move together — the module constant's docstring
    and the publishing guide's Response reach bullet (Honest boundaries) —
    and REG-5b in `docs/internal/invariants.md` states the bound itself
    with the same reachable/offline halves (PR #391 R5).
    Slice 6 of the registry train (issue #228) added the trust-root
    channel to this lane's surfaces: the gateway CONSUMES a signed
    fingerprint list (`<registry>/trust-roots.json` and its detached
    Ed25519 signature `trust-roots.sig`, beside the index) through
    `registry/trust.py`. The registry repository is to PUBLISH it and to
    RATIFY the format; at this revision it publishes none, so the format is
    the gateway's consumer contract awaiting agreement — the ADR
    `docs/adr/0001-contributor-execution-and-trust-cutover.md` requires
    that agreement before the cutover. Three surfaces move together when a
    refusal is added: the reason literal in `registry/trust.py`, the
    operator's refusal table in `docs/operator-guide.md` §12, and the
    module docstring's reason list — the first two are pinned equal, both
    directions, by `tests/cli/test_trust_provisioning_env.py`. The two
    environment keys (`BENCHWEAVE_TRUST_VERIFIER`,
    `BENCHWEAVE_TRUST_MINIMUM_SEQUENCE`) are serve-path reads and sit on
    the env-file allowlist (obligation 29).

28. **A release-machinery change, any line** (issue #380; the family
    umbrella `docs/internal/release-process-family.md` is also the
    gateway line's cut authority) → any line's publish workflow,
    `cliff.toml`, a tag scheme, a version source, or the family process
    doc itself moves `docs/internal/release-process-family.md` in the
    same change — the doc names machine mechanisms (lanes, workflows,
    guards), so a mechanism change that leaves the doc behind rots it
    silently.

29. **The serve env-file allowlist** (issue #422 increment 1) →
    `serve_env_file_keys()` (`src/benchweave/cli/env_file.py`) must cover
    every `BENCHWEAVE_*` key the serve path reads, or that key joins the
    documented exclusion set with a reason (`BENCHWEAVE_DATA_DIR`, `DB`,
    `HOST`, `PORT`). The inventory test pins the direct-read idiom only:
    keys read through constants or loop variables (the `BENCHWEAVE_UI` and
    quota-key idioms) are invisible to it, so a new serve-path env read
    added that way must be hand-checked against the allowlist. The SDK
    twin (`benchweave_sdk_server/env_file.py`) carries the same coupling
    for its two-key allowlist.

29. **The adapter-configuration surfaces** (issue #447; the design record's
    D6): the three verification legs must move together when any one moves —
    admission's `adapter_config_hash_mismatch` mirror
    (`src/benchweave/control/documents.py`, the semantic-mirror pass), the
    loader's `adapter_config_inventory_conflict` / `adapter_config_not_in_bundle`
    resolution against the verified inventory
    (`src/benchweave/registry/otdp_loading.py`, beside
    `resolve_otdp_contracts`, firing before plugin import), and the CON-10
    projection row (`adapter_configuration`). The descriptor triple
    (`integration.adapter.configuration.files`) is digest-pinned, so a byte
    change re-pins via repin; the drift this row guards is a LEG moving
    without its siblings — a mirror check weakened while the loader still
    refuses, or the projection dropping the triple while admission still
    verifies it. The sibling `decoders` triple (#443) is the same shape with
    its verification legs not yet landed (D6 of the #443 record — lands with
    the gateway adapter-configuration mirror when that slice arrives).

30. **The device-class table surface** (issue #499) → the published table,
    its state derivation and its preview set are GENERATED at assembly
    (`scripts/assemble_docs_site.py`), never hand-kept: implemented = a
    `class-*.json` in the ACTIVE class-reference family version (derived
    from the standards manifest, the runtime-schema path's own derivation —
    zero bump motion); planned = a row in
    `docs/internal/classref-sweep-plan.json` (slug and sweep slot only,
    append-only, the corpus wins for a landed slug — parallel sweep lanes
    never edit one shared file; the plan names POST-MVP future slots — the
    implemented set is the approved MVP set and the planned rows carry no
    schedule, the principal's mid-build ruling on #499). The public previews are byte-identical
    build-time copies of the authoring mockups at
    `user-guide/device-classes/`; they are CURRENT-tree arms in
    `verify_tree` (fold A-F1 — a release tag's bucket legitimately lacks
    previews for classes that landed after the tag), and nothing else from
    `docs/internal/` publishes. The gate is two-way
    (`tests/contract/test_docs_site_device_classes.py`): the row set equals
    corpus classes plus unlanded plan rows, every mockup is exactly one
    implemented row, the pair (class file, mockup) is atomic, and the
    copied bytes digest-match the authoring home — a red on a class or plan
    row landing anywhere is the tripwire doing its job, not noise. The
    front-door card links the table through the `stg-docs-prefix` token
    (issue #456's both-regime link), so no stamp-map motion.

31. **The name-screen surface** (issue #518) → the screen
    (`.claude/hooks/name-screen.mjs`), its three wirings (the
    `.claude/settings.json` PreToolUse entry, the `.githooks/` pair plus
    chain shims installed by `make hooks`, and the `name-screen` CI job),
    the tier-P pattern set, and the screen's suites under
    `.claude/hooks/tests/` (name-screen, name-screen-wiring,
    name-screen-fold, name-screen-pretooluse-paths, name-screen-message,
    name-screen-botmail)
    move together: a pattern added or
    retired lands in the screen and both suites' corpora in the same change
    (the pattern set mirrors `privacy-screen.mjs`'s deterministic classes —
    keep the two in step, both files say so); a wiring change moves the
    wiring suite's presence arms; the rubric's G0/G0b paragraphs name the
    machine command and move with it. The one hard refusal of this row: the
    list file itself never moves into any repo of the family — its default
    path is outside them by design, and no wiring reads a repo-relative
    path.

32. **The win_core count ratchet** (issue #459's slice 1; the #609/#612 gap) 🪝 → a file
    pinned in `tests/win_core_manifest.json` (its `files` keys, 254 rows today) has a
    pinned collected count, and ANY motion refuses `--check` until the manifest is
    refreshed. Refresh in the SAME commit as the count-moving change:
    `uv run python scripts/ci/win_core_manifest.py --refresh` (~6 s) — the refresh diff
    is the review surface, which is why the manifest is not self-updating and why
    auto-refresh would launder exactly the silent drop the ratchet exists to catch.
    The signal is edit-time: `drift-guard.mjs`'s `win-core-manifest-motion` rule keys on
    this manifest's own file set, so it warns on a pinned file and stays quiet on an
    unrelated edit, and it self-maintains as the manifest grows. **Its trigger is
    manifest-key edits, which is a strict SUBSET of the causes of count motion**, and the
    boundary is worth knowing: a parametrized test whose item list comes from a source the
    manifest does not pin can move a pinned total with the signal silent — `tests/ui_html/
    test_browser_patterns.py` parametrizes `list(patterns.pages())` from
    `packages/ui-html/src/benchweave_ui_html/patterns.py`, so adding a pattern page moves
    that row without touching a pinned file. `--check` still refuses it at commit time; the
    hook shortens the feedback loop, it does not close the class. This row exists because
    the obligation previously lived only in the CI-map TABLE below — a surface the
    numbered walk and the hook both read past — and four motions landed that way in one
    night, three of them discovered by a red `--check` at the end of a battery.

33. **The PR template surface** (BP-0153; the `pr-template` job) → the template's
    required section headings are the checker's contract: `.github/PULL_REQUEST_TEMPLATE.md`
    ↔ `scripts/ci/pr_template.py` (`RULES`) ↔ `tests/unit/test_pr_template.py` (the
    heading-match pin) ↔ this map's `pr-template` row. Renaming or removing a template
    heading without the checker and the pin is silent drift — the job would stop
    requiring the renamed section, and the frozen template would still look complete.
    The bot-body fill renders the same eight headings (issue #743):
    `scripts/ci/bot_pr_autofill.py` ↔ `tests/unit/test_bot_pr_autofill.py` ↔ this
    map's `bot-pr-autofill` row — a template heading renamed without the fill renders
    a body the gate refuses, so the fill's tests red with the checker's.

34. **The primitives catalogue** (BP-0152; the `primitives-catalogue` job) → adding,
    removing or reshaping a building block updates `docs/internal/primitives.yaml` in the
    same change, and every `docs/internal/architecture-map.md` row keeps an entry there.
    `scripts/check_primitives_catalogue.py` proves the listed paths exist, the ids are
    unique, and every map row has an entry; an entry with no map row is a warning, so the
    pair cannot drift silently.

## CI map

| Job | What it catches |
|---|---|
| `primitives-catalogue` | the primitives catalogue (BP-0152 rule 6; the rule 7 catalogue↔map sync): `scripts/check_primitives_catalogue.py` parses `docs/internal/primitives.yaml`, checks the required fields, unique ids, owner and review date, that every `roots`/`code`/`docs`/`adrs` path exists and stays inside the repository, and that every `docs/internal/architecture-map.md` row has an entry. An entry with no map row is a warning, so a new primitive cannot drift silently. It also refuses a value the contract needs to be a string, by field name; a catalogue or map that cannot be read as UTF-8, a catalogue that gives one key twice in one mapping, a catalogue that holds a scalar whose standard tag its text cannot fill, or a catalogue nested past the loader's limit, as INDETERMINATE (exit 2); a listed path that leaves the repository root by its text, read under the rules of POSIX or of Windows (a drive, a UNC or device prefix, a leading backslash, and a `..` written with backslashes each leave it), or by where it resolves, which is how a symbolic link leaves it, and a catalogue or map that resolves outside the repository root, as findings (exit 1); and a listed path the filesystem will not examine (exit 1). Every problem is one line, and no catalogue value can start a workflow command. PyYAML is the only dependency — no uv sync, no project install. Does NOT catch: an entry that no longer describes its code; a decision record that has been superseded (`.claude/deep-review/` has no supersession marker); or generation from the map — the entries are authored (rule 8 residual) |
| `gates` | submodules recursive; fixture keys materialised from secrets; `ruff check .`; the root format check (ADR 0661 — the locked scoped command over Python source and stubs only, so the byte-pinned paths stay excluded and Markdown stays out by ruling); config-driven `mypy` (bare — explicit path args drop `packages/sdk/src` from the build); `pytest -q -n auto -m "not timing and not browser"` (including the 200 contract-gate items collected from `docs/internal/ui-contract.md` via `testpaths` — live in the default run since G1e — plus the adapter agreement test, which pins the SDK↔gateway protocol mirror and the version triplet — see obligation 8, and the version-literal ZERO gate's pytest module, which runs ALL FIVE scopes (gateway, plugins, sdk, docs, scripts) over the real trees — issue #203 slices 1+7, issue #269 — and the docs claim register's pytest module, `tests/standards/test_docs_claims.py`, which subprocesses `scripts/standards/train_preflight.py --claims-only` over the real tree and asserts exit 0 (issue #459: 24 register rows at the fold landing, expectations derived from standards-manifest.json; refusals `docs_claim_stale:` / `docs_claim_anchor_lost:` / `docs_claim_anchor_ambiguous:` / `docs_claim_status_nonstable:`; the pre-push aggregate itself stays a LOCAL command, never a CI lane); `make check-sdk-standards` (main standards ↔ SDK lock ↔ vendored tree, plus the identity `adapter_api` derivation check, plus the served-set/policy-mirror lanes and the version-literal ZERO gate over the SDK scope only — `--scope sdk`) |
| `timing` | the real-paced set (`-m timing`: the two integration rig files whole, plus the contention and clamp cells in `tests/unit/test_otdp_bridge.py`), serialized on its own fresh VM within ~2 min of boot so its wall-clock bands are measured before any bulk-suite residue (page cache, draining threads, WAL checkpoints); complementary partition with `gates` — union = the full collection, structural by construction from the complementary markers, with the proof at PR time (the builder's collected-id set diff recorded in the PR body per the design's AR-1 — not an automated gate), and serial forever (xdist would reintroduce exactly the competition the split removes; issue #241 slice 1). Does NOT catch: a guarantee of a quiet host — a noisy neighbor can still stretch a band (except through the continuity belt's readers: since issue #241's plan-reading slice, 2026-10-20, the range gate reads the load-immune `pacing_plan_ms` recording and the axis test's retired absolute wall ceilings are replaced by one-sided couplings/floors/wiring pins, so a both-generations belt red after that slice is a fixture or recording-seam finding, not a load artifact — the recording has no clock in its path); slice 2's evidence-backed re-bands resolved as HOLD/document-only in that slice (2026-09-28); intra-lane ordering residue — review-fold disclosure: collection order runs the sequential-model battery before the continuity rig, so the rig measures after the lane's own earlier real-paced battery; the fresh-VM claim removes bulk-suite residue from other jobs, not ordering within this one; red-attribution is scoped — a red in the real-paced subset reads as a timing question, but the continuity file's ride-along logic tests can red as logic (the fold disclosure) |
| `windows` | the CORE subset (`pytest -q -n auto -m wincore --junitxml=windows-evidence.xml`, 20-minute timeout) on windows-latest — the platform-evidence lane scoped to the cross-platform core (issue #471; lane origin #207/#329 D2): W1 platform-branching source units (whole-module marks, probe-pinned by `tests/win_core_manifest.json`'s `w1_map`), W2 platform-sensitive semantics (per-test marks carrying CI-measured platform evidence), W3 the digest canary — the `.gitattributes` `eol=lf` posture stays canaried because the core always carries ≥1 digest-read test. The selection is ratcheted: `scripts/ci/win_core_manifest.py --check` (run by `tests/contract/test_win_core_partition.py` in gates) refuses any count growth/shrinkage and any w1_map drift until `--refresh`/hand-edit — every selection change is a visible diff. Fixture keys materialised identically to `gates`. Evidence posture: the test step carries `continue-on-error`, so a LISTED failing id is carried by the `::warning::` annotation, the job summary and the junitxml artifact and does NOT red the job (merge-verified's zero-red rollup rule unchanged); the #457 expected-failures baseline (`scripts/ci/windows_expected_failures.py` over the lane's own junit against the reviewed `tests/windows_expected_failures.json`) REDS the job on an unlisted failing id (new Windows breakage) or a healed `strict` row — rows the core selection does not collect are inert by design, skipped testcases are inert both ways; exit 2 (unreadable inputs, zero collected testcases, duplicate ids) blocks like any broken CI; setup failures and a timeout block like any broken CI. Does NOT catch: the COMPLEMENT (3,861 tests: the 4,075-test gates selection minus the 214-test core, this machine's collection at the #471 branch tip, 2026-10-15) — per-PR Windows evidence for it moved to the weekly `windows-full` lane (its row below); the timing/browser/ui/systemd lanes (Linux constructs — no Windows bands, no Windows browser evidence), lint/mypy (platform-neutral, run in `gates`) |
| `windows-full` | the WEEKLY full-selection Windows run (R1, issue #471): the gates selection (`-m "not timing and not browser"`) on windows-latest, schedule-triggered (cron "23 2 * * 1" Mondays; every other job guards out with `if: github.event_name != 'schedule'`, so the weekly run executes exactly this one job), timeout 45m. Purpose: the 3,861-test complement (4,075 gates selection − 214 core, this machine's collection at the #471 branch tip, 2026-10-15) keeps a per-week Windows reproduction surface and the #207 census's whole-run comparability survives the core subset's per-PR scoping. Same evidence posture plus the same #457 expected-failures comparison over the weekly artifact (same manifest; rows the full selection does collect are judged strict — the weekly lane is where the full-lane-only rows red on healing); continue-on-error on the test step, `::warning::` + summary + `windows-evidence-full-junit` artifact; setup failures block. Does NOT catch: per-PR corroboration of the complement (that is the scoping the owner ruled); a missed weekly run (schedule suppression on inactive default branches) is a gap to notice, not an error |
| `systemd` | unit-template render + `systemd-analyze verify` with rehearsed deployment preconditions (see obligation 9) |
| `device-plugins` (`dps150-independent`) | the version-literal zero gate over the plugins + docs scopes BEFORE the plugin project is isolated (obligation 20; completing D8/#233's plugin lane), then the plugin's own offline conformance, quality checks and build from its isolated copy |
| `package` (OS matrix: ubuntu + macos) | installed-wheel/SDK smoke against the built packages; the ui-html member wheel's standalone install proof (issue #302 REL: build + fresh-venv assertions — import from outside the checkout, version equality with `packages/ui-html/pyproject.toml`, the `pytest11` entry point, installed set exactly the package + its two declared runtime deps; plus the wheel resource census — issue #302 first release: the installed tree byte-compared against the checkout tree (every file, both directions) and `verify_vendored_assets() == []` run from the installed location, so packaging-config drift that drops or rewrites a shipped file class reds at PR time); `make check-sdk-standards`; the clean-venv ADC conformance control (issue #203 slice 1: the out-of-tree ADC plugin at its pre-restamp commit, `git archive`-installed, the built SDK wheel forced over the checkout pin, network blocked — 26/26 or red); and the derived-variable census selection (`tests/unit/test_derivation.py` + `tests/faults/test_derivation_faults.py`) — the lane where cross-platform binary64 agreement is actually measured for the installed-wheel context (Windows checkout-context agreement is the Windows lanes' measurement — core per-PR, the complement on the weekly `windows-full` lane — rows above; the matrix stays ubuntu + macos — the lane design's deferral D4) |
| `publish-ui-html` (release-triggered only) | the ui-html publish pipeline (issue #302 first release): build at the release tag with a tag-matches-pyproject assert that fails closed, 2-OS installed-wheel smoke including the resource census, PyPI trusted publishing via OIDC (the repository's only trusted-publishing `id-token: write` grant — the Pages deploy in docs.yml carries the other, job-scoped to its `publish-docs` since #509), and a PyPI JSON read-back asserting the wheel AND the sdist digests equal the built artifacts' bytes. A job-level guard skips all four jobs for any non-`ui-html-v` release, so a gateway `v*` release publishes nothing |
| `sdk-drift` | the packages/sdk declared-pin lane (issue #347 WS1, re-mechanized by #408 S2): the committed gitlink vs the DECLARED pin in `.gitmodules` (`pin = vX.Y.Z` or a 40-hex SHA), via `scripts/check_sdk_submodule_drift.py` — exit 1 when pin and gitlink disagree (the same-commit rule, enforced at every ref the lane observes — pushed refs in CI, plus the self-referential fast-lane arm locally; an intermediate of a split train is unobserved until pushed), exit 2 indeterminate (fail closed: no gitlink, pin absent or malformed, tag-pin resolution failed, undecodable bytes). Catches pointer-vs-pin agreement; CONSISTENCY stays `gates`' `make check-sdk-standards`. Annotations: a pin trailing the latest release is green with `::warning::` (pairing pending — the family-doc walk row reads it; the mechanical upgrade is a "trailing by >1 release is red" rule, re-accepting network dependence in that arm only); a fetch failure is `::notice::` on a SHA pin (the verdict is local) and indeterminate on a tag pin. The old cost accepted at review (#347) — the whole-repo red window between an SDK tag landing and the pointer bump — is REPEALED by this design: the window no longer reddens any lane |
| `name-screen` | the public-repo name screen's CI leg (issue #518, obligation 31): tier P over the added-lines diff AND the range's commit messages — `git log --format=%B <base>..HEAD \| name-screen --text` and `git diff --no-renames --unified=0 --diff-filter=ACM <base>...HEAD \| name-screen --diff` — the bypassed-hook path (local `make hooks` pre-commit/pre-push and the PreToolUse entry catch earlier; commit messages otherwise have no machine catch until pre-push). The screen SCRIPT runs from the base side, never the range's own copy (fold F4c); a branch-creation push screens against the default branch instead of the unavailable before-sha (fold F4b). Does NOT run tier L (the local list): an Actions-secret list is invisible to fork PRs and is a new exfiltration primitive for same-repo branches (design record #518 D2). Does NOT catch: names as plain prose anywhere (no list in CI, no shape to match), removed lines, pre-existing content, and the first push of the default branch itself (no base to diff against — the job notices and passes; fold F4b's disclosed residual). A `--no-verify` push that skips local hooks is screened here, not stopped here — this job is the catch, merge review is the stop |
| `hooks` | the hook suites' CI leg: `node --test --test-reporter=tap .claude/hooks/tests/`, then an assertion on the TAP totals (`# pass` >= 150 and `# fail` == 0). Until this job existed nothing ran the hook tests outside the author's machine, and on 2026-11-09 a HIGH drift-guard regression reached `main` with every arm green — the arms were topology-bound, so green proved only that they passed in one worktree. The floor is deliberately loose so ordinary additions and retirements do not churn it; what it catches is an empty or half-collected run, which otherwise reads exactly like a pass. Node-only, no uv, no Python: cheap enough that "keep CI fast" is never the reason to omit it. Does NOT catch: a suite whose arms are green for the wrong reason (that is a review question, not a lane), or any suite outside `.claude/hooks/tests/` |
| `pr-template` (`.github/workflows/pr-template.yml`; its own `pull_request` trigger set — `edited` and `ready_for_review` included, which ci.yml must not carry or every heavy lane would re-run on a body edit) | the pull request body gate (agentpractices BP-0153 rule 8): `scripts/ci/pr_template.py` grades the body against `.github/PULL_REQUEST_TEMPLATE.md` — the eight always-required sections present and non-empty after HTML comments are stripped (Intent citing the tracker issue `#N`, a system-recap row graded composes/extends/adds, a verification row carrying a real command and a non-placeholder result, exactly one cleanup option and an issue reference when "left for later"), plus the conditional SDK pointer (required when the changed-file list contains `packages/sdk`) and stack base (required when the base ref is not the default branch). Drafts are skipped until `ready_for_review` and re-graded on every later edit or push. The checker runs from the BASE side so a PR cannot neuter the gate that grades it; where the base predates its first landing the range's copy runs with a `::notice::` (the name-screen fallback, fold F4c). Exit contract: 0 green, 1 red, 2 unreadable input (fail closed). Unit teeth live in `tests/unit/test_pr_template.py`, including the heading-match pin against the real template. Does NOT catch: a body that satisfies every section with worthless text (the rubric grades quality; a parser cannot), review-comment quality, a PR with more than 3,000 changed files (the files endpoint truncates, so the SDK-pointer condition can miss), the landing PR grades with its own copy (disclosed bootstrap notice), and a PR that edits this workflow itself — on `pull_request` events the workflow definition comes from the head, so the required check name in the branch ruleset is the backstop |
| `bot-pr-autofill` (`.github/workflows/bot-pr-autofill.yml`; `pull_request` `opened` for `dependabot[bot]` plus `workflow_dispatch` for the batch backfill — issue #743, owner ruling option 1) | the bot-body fill: `scripts/ci/bot_pr_autofill.py` renders the eight template sections into a Dependabot body from the pull request's own metadata — the dependency name, the from→to range, and the body's http(s) upstream links — plus an issue reference (the opened path creates a per-bump tracker issue and closes it on merge; the dispatch path references the umbrella issue, default #743). The fill asserts no verification for the dependency itself: its Verification table records the script's own `pr_template` pass over the exact bytes posted, and points at the pull request's Checks tab without asserting outcomes. Fail-closed contract: a rendered body that fails `pr_template.validate` is never posted; an unparsable bump is filled with an explicit could-not-be-parsed statement instead of invented versions; a missing changed-file list skips the fill (it could hide a `packages/sdk` change from the conditional sections); non-http(s) links never ride into the fill; `--skip-if-filled` leaves a body that already carries the sections alone. The script runs from the DEFAULT branch (the pr-template posture). After posting, the workflow re-requests the pull request's failed pr-template run — a GITHUB_TOKEN body edit fires no `edited` event, and that workflow re-reads the body from the API at run time, so the re-run grades the filled bytes. Unit teeth live in `tests/unit/test_bot_pr_autofill.py` (the render passes the real checker for pip, actions and group shapes; hostile body content does not ride into the fill). Does NOT catch: a Dependabot recreate that replaces the filled body with the raw one (visible — the gate reds again until the dispatch re-runs), drift between the fill's prose and the bump's actual review state (the merge battery owns that), and a pull request that edits this workflow itself — on `pull_request` events the workflow definition comes from the head, so the script's default-branch checkout is the backstop |
| `ui-html-pin-freshness` (the SDK repository's own CI — push-to-main + weekly schedule + manual dispatch, not a gateway job) | the renderer pin's freshness signal (obligation 12, issue #294): the SDK's `scripts/check_pin_freshness.py` compares the `benchweave-sdk[server]` extra's exact `benchweave-ui-html` pin to the PyPI index — `::warning::` when the pin trails the latest release (the pin advances deliberately per train, PRD 12 Q5 — the registry drift job's CON-12 posture), red on any inability to determine (a green run never means "unknown"), red when the pin names a release the index does not serve. Catches FRESHNESS only; the pin's integrity stays `uv sync --locked` + the package verifier, and its shape is the SDK's `tests/test_ui_html_pin.py`. Does NOT catch: intra-train lag by design (warn-only until an escalation policy exists — #294 deferral D-3); the wheel-vs-tree digest cross-check (D-2, carried by the SDK bump train after the first post-founding release) |

What CI does **not** catch: every numbered obligation above that names a doc, a guide, or
a cross-repo push — those are the reviewer's, which is why G5 exists in the rubric. The
publish pipeline is release-triggered only — no PR run exercises it, and its first live
execution IS the release-time evidence (arms R1-R6 in the first-release design record).

## Testing conventions worth upholding

- **RED-sanity verification**: a bug-fix test must be shown to fail without the fix. `no
  tests ran` is a FAILED RED check — pytest exits 5 when it collects nothing; look for the
  collected count. Read counts from `--junitxml` attributes or exit codes, never from an
  output-filter summary (the rtk filter can print "No tests collected" over a green run).
- **Claim discipline**: a set named in prose is regenerated by a test from a mechanism; a
  guard states what it does not catch; *cannot/never* means structurally unrepresentable
  and says why inline, otherwise *is refused unless* plus the residual.
- **Parity tests are not contract tests**: transport parity (REST vs MCP) proves only
  symmetry — pin behavior against the frozen
  `standards/interface/0.1.0/interface-contract.md` (invariants CON-5). The WP07 lesson:
  a wrong failure code was test-pinned in three suites before the whole-branch review
  caught it.
- **Real-clock ms bounds live in the timing lane**: a wall-clock bound assert on
  a real clock (pacing bands, precision gates, busy-retry windows) carries the
  `timing` marker and runs serialized in the dedicated CI lane — or the quantity
  moves to an injected clock. `gates` runs `-n auto -m "not timing"`; an unmarked
  real-clock bound will flake in `gates` exactly the way issue #241's sweep
  rows did (marker-rot guard is the deferred D5). Timing-lane band readings that
  can absorb a transient host stall re-measure once through the one-shot cell
  belt (issue #241 slice 3): the reading is untouched, a gen-1 breach re-runs
  the cell once, and a fresh breach reds with both generations rendered —
  systematic looseness still reds; structural asserts and floors never trigger
  a re-roll themselves, but they evaluate whichever generation the belt returns
  — an absorbed gen-1 band breach skips gen-1's floor/structural verdicts,
  except the load-safe x1 floor, which asserts on both generations.
  Since issue #241's plan-reading slice (2026-10-20,
  `.claude/deep-review/2026-10-20-issue241-belt-cell-design.md`) the belt's
  reading is driving-signal domain: the range gate reads the cell's recorded
  `pacing_plan_ms` values (load-immune bookkeeping — no clock in the path),
  and the axis test's absolute wall ceilings are retired for one-sided
  couplings (`duration - axis <= 50`), a duration floor, posture and wiring
  pins, asserted belt-free; sustained host load can no longer reach either
  reader (the recording has no clock to stretch), so a both-generations belt
  red after that slice means a genuinely-loose fixture or a broken recording
  seam.
  Issue #241 slice 4's placement ruling adds three standing sentences
  (its design §1.5): a NEW test whose asserted property is purely
  order/budget semantics defaults to the injected clock (TestClock); a
  wall-measured disclosure quantity defaults to the timing lane with an
  in-run-relative ceiling (the D4' pattern — the ceiling references a
  quantity the same run stamped, the deterministic cut/status assert
  beside it, a synthetic band pin on the form); and the sentinel set is
  never skipped or made local-only — the timing lane stays the only
  enforced execution surface for the serialized model's disclosure, and
  the rule the #240 red-lane class was judged by only worked because the
  lane executed. The lane's residual budget is named, not open-ended:
  chronic-starvation exhaustion (a trial's fixed attempt budget exhausts
  on infrastructure sites, the composition rendered in the red) and
  sustained-stretch (three distinct band families breaching in one
  execution) are the tolerated-by-name families — a red without the
  family's signature is not in one.
- **`tests/faults/`** runs for any change touching `state/`, `control/`, or anything
  concurrency-shaped — it is the fault-injection arm of the suite.
- **Platform-conditional expectations key on a runtime capability probe**: probe the
  predicate the src branch actually keys on, assert the property in every branch (never
  a skip), and pin the other platform's shape on POSIX by simulating the primitive's
  absence — never static reasoning alone (issue #207: the dispose directory-fsync probe,
  the fw5 `time.tzset` guard, the Windows-shape simulations).
- **One RED→GREEN slice per commit** — the discipline that keeps every fix provable.
