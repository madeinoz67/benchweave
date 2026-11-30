"""Startup bench admission: the fixture lattice becomes the store inventory.

Issue #85: the lattice reaches the store only through the admission gate —
``admit_fixture_lattice`` (extracted from the recovery path) runs before any
write, so a lattice that fails admission refuses gateway startup with the
store untouched (all-or-nothing; see ``admit_startup_bench``).

WP08 Task 7 adds the fixture resolver session: the local registry surface
(``registry/resolver.py`` over ``fixtures/registry/``) the two registry
change kinds dispatch through. Construction mirrors
``tests/integration/test_registry_reuse.py`` — one signed origin-main, the
same trust root, namespace routing, the same admission budgets — no
parallel invention (controller ruling: mirror the proven pattern).
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchweave.content.store import ContentStore
from benchweave.control.documents import (
    _CONTRACTS,
    AdmittedDocuments,
    admit_documents,
    decode_resolution_document,
)
from benchweave.control.operator_acknowledgements import (
    ACKNOWLEDGEMENTS_FILENAME,
    load_operator_acknowledgements,
)
from benchweave.control.provider_settings import (
    PROVIDER_CONNECTIONS_FILENAME,
    TRANSPORT_SETTINGS_FILENAME,
)
from benchweave.registry.admission import AdmissionLimits
from benchweave.registry.authenticity import TrustRoot, load_trust_root
from benchweave.registry.manifests import Key
from benchweave.registry.resolver import LocalDirectorySource, OriginConfig, Resolver
from benchweave.registry.trust import TrustProvisioning, provision_trust_root
from benchweave.state.store import Store
from benchweave.vendoring import active_contract_family

# The fixture lattice as it exists under fixtures/execution/ (verified
# 2026-09-12): singular documents are exact names, only the device
# descriptors and procedures are families. commissioning.json is admitted
# explicitly (it is also the bench configuration document). package-lock.json
# is referenced by lattice documents but is not itself admitted here.
_EXTRA_DOC_PATHS = ("safety-policy.json", "run-binding.json")
_EXTRA_DOC_GLOBS = ("procedure-*.json",)

_LOG = logging.getLogger(__name__)


def _descriptor_paths_by_sha(fixtures_dir: Path) -> dict[str, Path]:
    """The ``descriptor-*.json`` family indexed by content digest."""
    return {
        hashlib.sha256(path.read_bytes()).hexdigest(): path
        for path in sorted(fixtures_dir.glob("descriptor-*.json"))
    }


def admit_fixture_lattice(
    fixtures_dir: Path,
    *,
    now_wall: str | None = None,
    contracts: Path = _CONTRACTS,
) -> AdmittedDocuments:
    """Resolve and admit the startup lattice (issue #85: CON-1's third caller).

    The resolution+admission body the recovery path has proven on every app
    start: read ``run-binding.json`` and resolve the pinned procedure by
    sha256 over the ``procedure-*.json`` family (absent → the
    missing-document ``FileNotFoundError``); map each
    ``bench.devices[].descriptor`` pin to its file over the
    ``descriptor-*.json`` family (absent → ``FileNotFoundError`` naming the
    device and sha prefix); then ``admit_documents`` — exact-byte decode,
    the vendored schemas, the S01/S02 mirrors, the issued-input extension
    and the full digest-pin lattice. The resolution parses (binding,
    bench) decode through the exact-byte decoder too, so a malformed
    document refuses with the typed ``schema:`` prefix instead of a raw
    ``JSONDecodeError``. Typed refusals (``schema:`` /
    ``digest_mismatch:`` / ``pin_absent:``) and file-level errors propagate
    to the caller: bootstrap logs ``startup_admission_rejected:`` and
    re-raises (refusing startup); recovery contains them
    (``recovery_admission_rejected:`` → skip run recovery).

    The provider lane (issue #147 increment 3): an optional
    ``transport-settings.json`` beside the lattice documents is passed to
    admission when it exists (``None`` otherwise — the closed default
    refuses provider-declaring descriptors), with ``now_wall`` for the
    approval-expiry arithmetic. The operator-acknowledgement lane (issue
    #219, D11) rides the same seam: an optional
    ``operator-acknowledgements.json`` beside the lattice documents loads
    to the per-device pin map admission's ``operator_acknowledgements``
    parameter takes — the one threading both THIS body's callers (startup
    and recovery) need, so a retained-but-out-of-range pin loads behind a
    recorded per-device acknowledgement instead of a hard
    ``startup_admission_rejected:`` / contained recovery refusal. A file
    that fails its loader refuses like any other admission input.
    ``contracts`` threads the composition-resolved corpus directory (issue
    #176 increment 2 seam); the default is the frozen ACTIVE literal.
    """
    binding = decode_resolution_document(fixtures_dir / "run-binding.json", "binding")
    procedure_sha = str(binding["procedure"]["sha256"])
    procedure_path = next(
        (
            path
            for path in sorted(fixtures_dir.glob("procedure-*.json"))
            if hashlib.sha256(path.read_bytes()).hexdigest() == procedure_sha
        ),
        None,
    )
    if procedure_path is None:
        raise FileNotFoundError("binding-pinned procedure not found under fixtures")
    bench = decode_resolution_document(fixtures_dir / "bench.json", "bench")
    by_sha = _descriptor_paths_by_sha(fixtures_dir)
    descriptor_paths: dict[str, Path] = {}
    for device in bench["devices"]:
        device_id = str(device["id"])
        sha = str(device["descriptor"]["sha256"])
        path = by_sha.get(sha)
        if path is None:
            raise FileNotFoundError(
                f"bench device {device_id} pins descriptor sha256 {sha[:12]} "
                f"not present under {fixtures_dir}"
            )
        descriptor_paths[device_id] = path
    settings_path = fixtures_dir / TRANSPORT_SETTINGS_FILENAME
    # The commissioned-endpoint sibling (issue #568): discovered beside the
    # settings file exactly as the settings file is discovered, and required
    # by admission iff the settings bind connections (the presence rule
    # refuses there, so this lane only ever PASSES the path).
    connections_path = fixtures_dir / PROVIDER_CONNECTIONS_FILENAME
    ack_path = fixtures_dir / ACKNOWLEDGEMENTS_FILENAME
    return admit_documents(
        procedure_path=procedure_path,
        policy_path=fixtures_dir / "safety-policy.json",
        bench_path=fixtures_dir / "bench.json",
        binding_path=fixtures_dir / "run-binding.json",
        commissioning_path=fixtures_dir / "commissioning.json",
        descriptor_paths=descriptor_paths,
        provider_settings=settings_path if settings_path.is_file() else None,
        provider_connections=(connections_path if connections_path.is_file() else None),
        operator_acknowledgements=(
            load_operator_acknowledgements(ack_path) if ack_path.is_file() else None
        ),
        now_wall=now_wall,
        contracts=contracts,
    )


def admit_startup_bench(
    store: Store,
    content: ContentStore,
    fixtures_dir: Path,
    *,
    now: str,
    contracts: Path = _CONTRACTS,
) -> dict[str, Any]:
    # Admission first, writes second (issue #85): the lattice passes the
    # same gate execution and recovery pass before the store holds a bench
    # row, a device row, a content row or a bumped generation. Every
    # ADMISSION refusal precedes all writes (all-or-nothing for refusals);
    # a write-phase failure after admission — e.g. a truncated unpinned
    # family member crashing the cache loop's parse mid-write — is a
    # pre-existing residual, not closed here (design record D6).
    try:
        docs = admit_fixture_lattice(fixtures_dir, now_wall=now, contracts=contracts)
    except Exception as error:
        # Mirrors recovery_admission_rejected's shape (class + message, the
        # typed prefixes ride inside); uvicorn turns the re-raised lifespan
        # exception into a startup failure the service manager can act on.
        _LOG.error("startup_admission_rejected: %s: %s", type(error).__name__, error)
        raise
    bench_path = fixtures_dir / "bench.json"
    if not bench_path.is_file():
        raise FileNotFoundError(f"no bench document under {fixtures_dir}")
    bench_raw = bench_path.read_bytes()
    bench = json.loads(bench_raw)
    bench_id = str(bench["id"])

    commissioning_path = fixtures_dir / "commissioning.json"
    if not commissioning_path.is_file():
        raise FileNotFoundError(f"no commissioning document under {fixtures_dir}")
    commissioning_raw = commissioning_path.read_bytes()
    commissioning_text = commissioning_raw.decode()
    commissioning = json.loads(commissioning_raw)

    generation = store.current_generation(bench_id) or store.bump_generation(bench_id, now)
    store.put_bench(
        bench_id,
        generation,
        str(bench.get("qualification", "observation")),
        commissioning_text,
        str(bench.get("licence", "proprietary")),
        now,
    )
    stored: list[str] = [
        content_sha(
            content,
            bench_raw,
            bench,
            now,
            family_schema_id=_family_or_legacy(contracts, "bench.schema.json"),
        ),
        content_sha(
            content,
            commissioning_raw,
            commissioning,
            now,
            family_schema_id=_family_or_legacy(contracts, "commissioning.schema.json"),
        ),
    ]

    by_sha = _descriptor_paths_by_sha(fixtures_dir)
    for device in docs.bench["devices"]:
        # Device rows follow the bench's pins, not the descriptor glob: a
        # pinned file absent from the lattice is a startup refusal, and an
        # unpinned extra file is cache-only (D5) — never an inventoried
        # device. The row's id is the descriptor's own id from the
        # admission projection (CON-10; the bench-device-id/descriptor-id
        # conflation is pre-existing, deliberately preserved — D1), and
        # identity_state "matched" is an evidenced claim: admission
        # verified the bench's {id, version, sha256} pin against these
        # exact bytes.
        bench_device_id = str(device["id"])
        view = docs.descriptors[bench_device_id]
        raw = by_sha[str(device["descriptor"]["sha256"])].read_bytes()
        descriptor = json.loads(raw)
        # The admission record OWNS the persisted acknowledgement (issue
        # #219, D11): this load's pin record — the acknowledgement it ran
        # behind with ``now`` as its recorded_at stamp — lands on the
        # device's row; None for every device that needed none, and
        # whole-row replace means a withdrawn acknowledgement cannot
        # linger past the next admission.
        acknowledgement = docs.pins[bench_device_id].acknowledgement
        store.put_device(
            str(view["id"]),
            bench_id,
            generation,
            json.dumps(view["profiles"]),
            raw.decode(),
            "matched",
            str(descriptor.get("licence", "proprietary")),
            now,
            acknowledgement_json=(
                json.dumps(acknowledgement) if acknowledgement is not None else None
            ),
        )

    # Fold row 12 (issue #450): the descriptor family identity the cache
    # loop records at store time — the ACTIVE corpus's descriptor schema
    # ``$id``. A FAMILY claim, not a validation claim (final-fold row 9):
    # a cache-only member is not schema-validated, so no validating
    # identity exists to record, and classification is by family across
    # every retained version (the stability arms pin that vintage ``$id``
    # rows classify identically); the pinned twins hit the digest-join
    # rule first.
    descriptor_family_id = _family_or_legacy(
        active_contract_family("otdp"), "otdp-device-descriptor.schema.json"
    )
    for descriptor_path in sorted(fixtures_dir.glob("descriptor-*.json")):
        # The whole descriptor family still lands in the content store
        # (cache-by-digest; run spool resolves from it). Unpinned family
        # members stay cache-only and meet the gate when a binding pins
        # them (D5: run admission is the backstop).
        raw = descriptor_path.read_bytes()
        descriptor = json.loads(raw)
        stored.append(
            content_sha(content, raw, descriptor, now, family_schema_id=descriptor_family_id)
        )
        # The descriptor-relative pinned provider contract joins the cache
        # (issue #568): digest-verified against the pin, cached under the
        # provider-contract family identity — the seam's provider-window
        # pre-check resolves it digest-addressed from the store exactly as
        # it resolves the descriptors, so the wire-visible early refusal is
        # live in production (an unstored contract keeps the inverted-guard
        # skip; the worker's gate is authoritative either way). Resolution
        # failures are silent here: admission refuses with its own typed
        # prefix against the true state (the _spool_provider_document
        # posture).
        transport = descriptor.get("transport")
        provider = transport.get("provider") if isinstance(transport, dict) else None
        if isinstance(provider, dict) and isinstance(provider.get("path"), str):
            contract_path = descriptor_path.parent / provider["path"]
            try:
                contract_raw = contract_path.read_bytes()
            except OSError:
                continue
            if hashlib.sha256(contract_raw).hexdigest() != provider.get("sha256"):
                continue
            provider_family_id = _family_or_legacy(
                active_contract_family("otdp"), "otdp-transport-provider.schema.json"
            )
            stored.append(
                content_sha(
                    content,
                    contract_raw,
                    json.loads(contract_raw),
                    now,
                    family_schema_id=provider_family_id,
                )
            )

    for name, schema_name in (
        ("safety-policy.json", "safety-policy.schema.json"),
        ("run-binding.json", "run-binding.schema.json"),
    ):
        path = fixtures_dir / name
        if not path.is_file():
            raise FileNotFoundError(f"lattice document {name} missing under {fixtures_dir}")
        raw = path.read_bytes()
        stored.append(
            content_sha(
                content,
                raw,
                json.loads(raw),
                now,
                family_schema_id=_family_or_legacy(contracts, schema_name),
            )
        )
    for pattern, schema_name in (("procedure-*.json", "procedure.schema.json"),):
        family_schema_id = _family_or_legacy(contracts, schema_name)
        for path in sorted(fixtures_dir.glob(pattern)):
            raw = path.read_bytes()
            stored.append(
                content_sha(content, raw, json.loads(raw), now, family_schema_id=family_schema_id)
            )
    return {"bench_id": bench_id, "documents": stored}


def content_sha(
    content: ContentStore,
    raw: bytes,
    parsed: dict[str, Any],
    now: str,
    *,
    family_schema_id: str | None = None,
) -> str:
    """Store one document keyed by content digest. ``schema_id`` records
    the identity the WRITER can vouch for — and only the writer (final-fold
    row 1, issue #450: the document's own declared ``$schema``/``schema_id``
    must never steer the stored identity; an adversary-authored cache-only
    descriptor declaring an execution urn served operator, and one
    declaring a foreign URL escaped to the fallback — the contract forbids
    both, the marker is the gateway's derivation, never the author's
    claim). Precedence: the family identity the writer knows (fold row 12 —
    a FAMILY claim, not a per-document validation claim: classification is
    by family across every retained version, and a cache-only member is
    not schema-validated, so no validating identity exists to record); else
    the legacy admission urn. The document's declared identity is read only
    by callers that know no family — every PRODUCTION caller passes one
    (the gateway source's five sites and the evidence CLI); the test tree
    exercises the declared branch directly, and no production path reaches
    it. First admission
    wins (``put_document``), so rows stored before these changes keep their
    stored identity — no migration (the vintage divergence is disclosed in
    the corpus basis description)."""
    sha = hashlib.sha256(raw).hexdigest()
    if family_schema_id is not None:
        schema_id = family_schema_id
    else:
        declared = parsed.get("$schema") or parsed.get("schema_id")
        schema_id = str(declared if declared else "urn:stg:admitted")
    content.put_document(raw, sha, parsed, schema_id, now)
    return sha


def _corpus_schema_id(directory: Path, filename: str) -> str | None:
    """One corpus schema's ``$id`` — the family identity ``content_sha``
    records for documents of that family (``None`` when the schema is
    unreadable or carries no ``$id``: the legacy fallback applies, never a
    fabricated identity)."""
    try:
        value = json.loads((directory / filename).read_text(encoding="utf-8")).get("$id")
    except (OSError, ValueError):
        return None
    return str(value) if value else None


def _family_or_legacy(directory: Path, filename: str) -> str:
    """The writer's family identity for one document family — never
    ``None``, so ``content_sha``'s declared-identity branch (final-fold
    row 1) is unreachable from bootstrap: an unreadable corpus schema
    degrades to the legacy admission urn, not to the author's claim."""
    return _corpus_schema_id(directory, filename) or "urn:stg:admitted"


# --- WP08 Task 7: the fixture resolver session --------------------------------

#: The one origin the gateway routes: the committed fixture catalogue's
#: signed origin-main (scope ruling: fixture registry only — no curated
#: remote publication paths, no network egress, no new registry
#: capabilities; this is wiring, not extension).
REGISTRY_ORIGIN = "origin-main"
REGISTRY_NAMESPACES = ("benchweave",)
#: Admission budgets mirrored verbatim from test_registry_reuse's proven
#: construction (sized for the contract-test fixture catalogue).
REGISTRY_ADMISSION_LIMITS = AdmissionLimits(
    max_archive_bytes=1_000_000, max_files=100, max_unpacked_bytes=1_000_000
)


@dataclass
class RegistrySession:
    """One gateway-local resolver session over the fixture registry.

    Constructed once (``build_registry_session``) and attached to the
    Operations seam; the two registry change kinds dispatch through it
    (resolve → admit → activate). ``high_water`` is the session's mutable
    rollback view shared between resolve and admit — the same map
    threading test_registry_reuse proves; admission also persists it under
    ``<cache_root>/high-water.json`` so the enforced sequences survive
    restarts. ``records_dir`` is the BASE for per-bench activation records
    (``<records_dir>/<bench_id>/activation-<n>.json``) — generations are
    per-bench, so the audit trail partitions by bench to keep record
    identities (the new generation) collision-free across benches.
    ``advisories_dir`` and ``status_cache`` (issue #226 slice 4) serve the
    run-build status consult: append-once operator-delivery records and
    the per-session view cache, set here explicitly — never derived by
    convention.
    """

    resolver: Resolver
    #: Trust roots admission re-checks statuses against, keyed by registry
    #: id — must cover every origin the resolver routes.
    roots: dict[str, TrustRoot]
    high_water: dict[Key, int]
    cache_root: Path
    lock_path: Path
    records_dir: Path
    limits: AdmissionLimits
    #: Operator-delivery records for consulted advisories and surfaced
    #: approval drift: append-once canonical JSON per delivery identity
    #: (a sibling of ``activations/``, per-release rather than per-bench).
    advisories_dir: Path
    #: Per-session status-view cache keyed by release key. A fresh session
    #: starts cold — the honest freshness floor: a process restart forces
    #: re-reads. In-memory only, never persisted.
    status_cache: dict[Key, StatusView]
    #: Consult-water per release key (issue #226, fold adv1-F1): the
    #: highest sequence the run-build consult has AUTHENTICATED for the
    #: release — lifecycle refusals included, so a revoked view raises
    #: it. In-memory only, like the view cache: a restart resets it to
    #: the persisted admission floor (the named cross-restart residual,
    #: tied to the Q19 re-issue — durable water is design work, not a
    #: fold).
    consult_water: dict[Key, int]
    #: Registry clock (status expiry / future-time / sequence gates).
    now_ns: Callable[[], int]
    registry_id: str = REGISTRY_ORIGIN


@dataclass(frozen=True)
class StatusView:
    """One release's origin-verified status view, as of one consult.

    The per-session consult cache's value (issue #226 slice 4): the
    verified status content, the served digest it was verified over, and
    the ORIGIN-READ time the staleness bound counts from. The stamp is
    the read, never a cache hit — refreshing it on hits would let a
    continuously-consulted release serve a pre-revocation view forever.
    """

    status: dict[str, Any]
    served_sha256: str
    consulted_at_ns: int


def build_registry_session(
    registry_dir: Path,
    work_root: Path,
    *,
    now_ns: Callable[[], int],
    production: bool = False,
    trust: TrustProvisioning | None = None,
) -> RegistrySession:
    """Construct the fixture resolver session (the proven pattern).

    ``registry_dir`` is the committed fixture catalogue (``fixtures/registry``):
    the origin-main trust root loads from ``keys/main.pub.pem`` and its
    releases serve from ``origin-main/`` under the ``benchweave`` namespace
    — the exact construction ``tests/integration/test_registry_reuse.py``
    exercises, minus the fault-injection extras this gateway never routes
    (origin-b stays absent, present-never-routed is a test posture, not a
    gateway capability). ``work_root`` owns the session's local state:
    ``cache/`` (content-addressed admission cache), ``packages.lock.json``
    (the package lock each admission writes) and ``activations/`` (per-bench
    activation records). Signature posture is the fail-closed default
    (``required``): every manifest and status is verified against the trust
    root.

    Trust posture (CR-40, issue #228). With no ``trust`` provisioning the
    root is loaded as it sits — the pre-cutover and development workflow.
    With a ``trust`` provisioning (an independently provisioned verifier),
    the root is trusted only after the signed fingerprint list vouches for
    it; every refusal names its reason (``registry/trust.py``), and the
    session's sequence floor persists as ``<work_root>/trust-metadata-floor.json``.

    ``production`` (Q17, issue #228): the resolver then refuses to hold an
    unsigned development origin. It is armed by ``BENCHWEAVE_ENV=production``
    at the entry point; the default posture is development.
    """
    root_pem_path = registry_dir / "keys" / "main.pub.pem"
    root = (
        provision_trust_root(REGISTRY_ORIGIN, root_pem_path, trust)
        if trust is not None
        else load_trust_root(REGISTRY_ORIGIN, root_pem_path)
    )
    origins: dict[str, OriginConfig] = {
        REGISTRY_ORIGIN: OriginConfig(
            registry_id=REGISTRY_ORIGIN,
            root=root,
            source=LocalDirectorySource(registry_dir / "origin-main"),
            namespaces=REGISTRY_NAMESPACES,
        )
    }
    return RegistrySession(
        resolver=Resolver(origins, production=production),
        roots={REGISTRY_ORIGIN: root},
        high_water={},
        cache_root=work_root / "cache",
        lock_path=work_root / "packages.lock.json",
        records_dir=work_root / "activations",
        advisories_dir=work_root / "advisories",
        status_cache={},
        consult_water={},
        limits=REGISTRY_ADMISSION_LIMITS,
        now_ns=now_ns,
    )
