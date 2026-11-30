"""The core-operations seam: both adapters dispatch here and nowhere else."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from benchweave.content.store import ContentStore
from benchweave.control.clocking import SystemClock
from benchweave.control.coordinator import _iso_plus_ms, _parse_utc
from benchweave.control.documents import (
    _CONTRACTS,
    _check_run_floor,
    _check_unattended_grant,
    _classify_execution_pin,
    _corpus_root_of,
    _refuse_execution_pin,
    check_provider_grant_window,
    classify_descriptor_pin,
)
from benchweave.control.documents import (
    AdmissionRejected as DocumentAdmissionRejected,
)
from benchweave.interfaces import errors
from benchweave.interfaces.bootstrap import RegistrySession
from benchweave.interfaces.identity import Identity, IdentityRejected, validate
from benchweave.interfaces.validation import (
    VENDORED_INTERFACE_VERSION,
    SeamValidator,
)
from benchweave.registry.activation import ActivationRejected, activate
from benchweave.registry.admission import AdmissionRejected, Admitted, Approval, admit
from benchweave.registry.authenticity import AuthenticityRejected
from benchweave.registry.schemas import RegistryRejected
from benchweave.standards.manifest import StandardsError
from benchweave.state.store import Conflict, Lease, LeaseNotActive, Store
from benchweave.vendoring import active_contract_family

# D4 (interface-errata slice): operational context that left the event wire
# lands here — the closed event def has no free-form channel, so reasons,
# request ids and failure counts are logged server-side, joinable to their
# event by run/stream identity.
_LOG = logging.getLogger(__name__)

if TYPE_CHECKING:
    from benchweave.interfaces.worker import RunWorker

PERMISSION_SCOPES = {
    "observe": "stg:observe",
    "control": "stg:control",
    "admin": "stg:admin",
}
# Permission tiers are a hierarchy: a permission name is the MINIMUM tier.
# An identity passes iff it holds any scope at or above that tier
# (observe ⊆ control ⊆ admin).
TIER_SATISFIES: dict[str, frozenset[str]] = {
    "observe": frozenset({"stg:observe", "stg:control", "stg:admin"}),
    "control": frozenset({"stg:control", "stg:admin"}),
    "admin": frozenset({"stg:admin"}),
}
# Deliberately a public constant, not a secret (documented decision):
# the cursor MAC only binds a pagination cursor to the principal that minted
# it, and events_get independently re-authorises the stream against the
# requested bench — forging a cursor buys an attacker nothing beyond choosing
# an arbitrary sequence number they could request anyway. The constant is
# listed in app_entry._KNOWN_PUBLIC_SECRETS so production posture refuses it
# as a gateway secret. Revisit only if cursors ever carry more than
# (principal, sequence) or the re-authorisation on read is removed.
_CURSOR_SECRET = b"wp07-cursor-v1"  # principal-binding only, not an auth secret

# §5 live-run states (interface/0.1.0 run.state enum): a run owns its bench
# from acceptance until its queue state closes terminal — the D9 busy oracle
# reads exactly these states via Store.list_run_states.
LIVE_RUN_STATES = frozenset({"accepted", "running", "protecting"})

# Registry-layer refusals that mean "the registry does not carry this
# target" — surfaced as ``not_found``; every other registry gate refusal
# (revocation, expiry, rollback, budgets, authenticity) is a decided
# ``policy_denied`` (WP08 Task 7 wiring).
_REGISTRY_NOT_FOUND_REASONS = frozenset(
    {"unknown_release", "missing_dependency", "unrouted_namespace", "cross_origin_fallback"}
)


def require_permission(identity: Identity, permission: str) -> None:
    if identity.scopes.isdisjoint(TIER_SATISFIES[permission]):
        raise errors.OperationFailure(
            errors.failure(
                "forbidden", f"missing scope {PERMISSION_SCOPES[permission]}", retry="never"
            )
        )


def scoped_request_key(principal: str, operation: str, request_id: str) -> str:
    """§9 request scoping: identical request ids in different principal
    namespaces (or under different operations) never collide."""
    return hashlib.sha256(f"{principal}|{operation}|{request_id}".encode()).hexdigest()


def is_owner_or_admin(identity: Identity, owner: str) -> bool:
    """§6 owner-or-admin: the resource owner, or any admin-tier identity.

    The ONE predicate behind both §6 non-holder denials on this seam —
    run_cancel's scoping and the D12 takeover holder check — shared, never
    forked, so the two can never drift apart.
    """
    return identity.principal == owner or not identity.scopes.isdisjoint(TIER_SATISFIES["admin"])


def encode_cursor(stream: str, sequence: str, principal: str) -> str:
    payload = json.dumps([stream, sequence, principal]).encode()
    mac = hmac.new(_CURSOR_SECRET, payload, hashlib.sha256).digest()[:8]
    return base64.urlsafe_b64encode(mac + payload).decode()


def decode_cursor(token: str, principal: str) -> tuple[str, str] | None:
    try:
        raw = base64.urlsafe_b64decode(token.encode())
        mac, payload = raw[:8], raw[8:]
        stream, sequence, bound = json.loads(payload)
    except Exception:
        return None
    expected = hmac.new(_CURSOR_SECRET, payload, hashlib.sha256).digest()[:8]
    if not hmac.compare_digest(mac, expected):
        return None
    if bound != principal:
        return None
    return stream, sequence


def _default_now_epoch() -> int:
    """Wall-clock epoch default for approval-token validation; deployments
    inject their own clock (WP08 wiring), tests inject a fixed one."""
    return int(time.time())


def _bench_configuration_ref(row: dict[str, Any]) -> dict[str, str]:
    """The commissioned bench configuration document ref — the anchor the
    bench projection serves and every bench-stream event of non-run kinds
    pins (D4, interface-errata slice)."""
    configuration_text = row["configuration_json"]
    configuration = json.loads(configuration_text)
    return {
        "id": str(configuration.get("id", row["bench_id"])),
        "version": str(configuration.get("version", "1")),
        "sha256": hashlib.sha256(configuration_text.encode()).hexdigest(),
    }


def _resolve_event_evidence(store: Store, bench_id: str, run_id: str | None) -> dict[str, str]:
    """Resolve the closed document ref an event pins when the emitter
    supplies none (D4, interface-errata slice): the run's binding document
    for run-scoped emissions, else the stream's commissioned bench
    configuration. Emitters guarantee one of the two exists; neither
    resolving is a programming error raised loudly, never a schema-violating
    empty evidence object on the wire."""
    if run_id is not None:
        run = store.get_run(run_id)
        if run is not None:
            ref = run["binding"]
            if set(ref) == {"id", "version", "sha256"}:
                return {
                    "id": str(ref["id"]),
                    "version": str(ref["version"]),
                    "sha256": str(ref["sha256"]),
                }
            _LOG.warning(
                "event evidence fallback: run %s has a non-ref binding row"
                " (keys %s); pinning the bench configuration",
                run_id,
                sorted(ref),
            )
    bench = store.get_bench(bench_id)
    if bench is not None:
        return _bench_configuration_ref(bench)
    raise ValueError(
        f"no document anchor for event on bench {bench_id!r}"
        f" (run {run_id!r} has no row and the bench has no configuration)"
    )


# --- interface 0.1.1 emissions (issue #450: rows 3/5 + D2/F4) -------------------
#
# The revision's four wire additions all emit at ONE seam site per surface,
# shared by both transports (A13): the paged limit echo, the content-origin
# twin (document_get, run_check, device objects), and the OTDP conformance
# object (device objects). All are additive-optional in the 0.1.1 corpus.

#: Row 5's gateway kind (fold row 13, issue #450): derived from the
#: approval document's CONTENT SHAPE — the four-key binding quartet
#: ``verify_approval`` requires (Decision 7) — never from a writer's
#: self-declared schema identity: production approvals arrive from
#: operator tooling that names no schema, so the kind must not depend on
#: a self-declaration. The retired ``_GATEWAY_SCHEMA_SUFFIXES`` shape
#: (``urn:stg:approval`` / ``urn:stg:terminal-record``) had no production
#: writers — approval was hand-crafted test rows only, and the
#: terminal-record family has no content-store emitter (the run row
#: carries terminal records).
_APPROVAL_BINDING_KEYS = frozenset(
    {"change_id", "expected_generation", "approver_principal", "policy_version"}
)


@lru_cache(maxsize=1)
def _descriptor_required_keys() -> frozenset[str]:
    """The ACTIVE descriptor schema's root required keys — the structural
    mark of descriptor-shaped content (narrow-fold row B, manifest-derived
    like the family sets, never a hand-listed shape rule). A document
    carrying ALL of them is descriptor-shaped whatever its store age or
    stored identity, so the gateway kind is structurally unreachable for
    it — the laundering row 2 closed for stamped rows, extended to vintage
    rows by shape. An unreadable corpus degrades to the empty set (the
    guard becomes a no-op, never a false gateway refusal of its own)."""
    root = active_contract_family("otdp")
    try:
        schema = json.loads(
            (root / "otdp-device-descriptor.schema.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):  # pragma: no cover - a vanished corpus root
        return frozenset()
    required = schema.get("required", [])
    keys = frozenset(str(key) for key in required if isinstance(key, str))
    return keys or frozenset()


def _is_approval_document(parsed: dict[str, Any]) -> bool:
    """The approval binding shape: all four binding keys present (extra
    keys allowed) AND the content is not descriptor-shaped — the exact set
    ``verify_approval`` validates (final-fold row 3 aligned the two). The
    shape conjunct is narrow-fold row B's structural closure: a
    descriptor-shaped document can never wear the gateway kind, regardless
    of store age or stored identity (row 2 closed the stamped lane; this
    closes the vintage lane the refute reopened)."""
    return _APPROVAL_BINDING_KEYS.issubset(parsed) and not (
        _descriptor_required_keys().issubset(parsed)
    )


def _require_integer_page_limit(operation: str, limit: int) -> None:
    """Fold row 15 (issue #450): refuse a non-integer page limit as typed
    ``invalid_request`` BEFORE any slicing. Draft 2020-12's ``integer``
    accepts an integral float, and ``rows[:2.0]`` then raised a raw
    TypeError — the seam owns the refusal, not the store. What this guard
    does not catch: out-of-bounds integers and the bool form — the corpus
    schema's own bounds (minimum 1, maximum the published page cap)
    refuse those at the same validate step (bool is not a JSON integer)."""
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise errors.OperationFailure(
            errors.failure(
                "invalid_request",
                f"{operation}: limit must be an integer, got {type(limit).__name__}",
            )
        ) from None


@lru_cache(maxsize=1)
def _family_schema_ids(standard_id: str, filename: str) -> frozenset[str]:
    """One retained corpus family's schema ``$id`` set (manifest-derived —
    the corpus root follows the manifest's active version, and every
    retained version dir's schema names its own URN; never a version
    literal). Cached per (standard, filename): the corpus moves only at
    bumps, and a test's scratch corpus re-points ``_otdp_corpus`` rather
    than this set. The OTDP set feeds the descriptor-schema-id basis —
    reachable on schema-valid state since fold row 12 (the bootstrap
    writer stamps the family identity at store time; the cache-only
    census cell exercises it), not only through a legacy row's
    self-declared URN."""
    root = active_contract_family(standard_id).parent
    try:
        candidates = sorted(root.glob(f"*/{filename}"))
    except OSError:  # pragma: no cover - a vanished corpus root
        return frozenset()
    ids: set[str] = set()
    for path in candidates:
        try:
            value = json.loads(path.read_text(encoding="utf-8")).get("$id", "")
        except (OSError, ValueError):
            continue
        if isinstance(value, str) and value:
            ids.add(value)
    return frozenset(ids)


def _document_origin(store: Store, doc: dict[str, Any], sha: str) -> dict[str, Any]:
    """Row 5/D2 (interface 0.1.1): the content-origin twin — a pure
    derivation over the stored row plus the admitted inventory (no store
    migration; issue #450 §3.4's ordered rules, total over the served set).
    Final-fold row 2 fixed the ORDER, not just the tuning, and narrow-fold
    row B extended the closure from writer scope to content scope: STORE
    EVIDENCE (the digest join and the writer-recorded family identities)
    decides before any content-shape rule can, and DESCRIPTOR-SHAPED
    content (the schema's own required keys all present) can never
    classify gateway at all — whatever its store age or stored identity
    (at the final-fold base a stamped cache-only descriptor carrying the
    approval quartet served gateway; the narrow refute reopened the same
    laundering through a VINTAGE unstamped row, and this closes both):

    1. ``plugin`` — the row's sha256 equals an admitted device's descriptor
       digest (the CON-10 projection join), or its schema_id names the
       descriptor family: the bootstrap writer RECORDS that identity at
       store time for descriptor-family members (fold row 12 — a FAMILY
       claim, not a per-document validation claim; the stability arms pin
       that vintage ``$id`` rows classify identically), and a legacy row
       that itself declared a vendored descriptor URN matches the same set
       (the disclosed over-marking direction). Plugin results carry the
       descriptor ref triple when the descriptor declares a version
       (final-fold row 4: a versionless descriptor serves no fabricated
       version — the triple is omitted).
    2. ``operator`` — the schema_id names the execution family (the lattice
       writer records the family's schema identity at store time — fold
       row 12; a legacy self-declared match reads the same set); anything
       else falls to 3.
    3. ``gateway`` — the document carries the approval binding shape (the
       four-key quartet ``verify_approval`` validates) AND is not
       descriptor-shaped; reached only when no store evidence named a
       family, which is exactly the operator-tooling approval shape (no
       in-tree writer exists — the fold's row-13 finding).
    4. ``operator``/``unclassified-fallback`` — the honest residual (kind
       still served — nothing serves unkinded).

    The kind is the gateway's derivation, never the document author's
    claim; over-marking (an operator document carrying a descriptor URN)
    is the conservative direction, disclosed in the schema description."""
    schema_id = str(doc["schema_id"])
    parsed = doc["content"]
    if sha in store.device_descriptor_digests():
        origin: dict[str, Any] = {"kind": "plugin", "basis": "admitted-device-ref"}
        triple = _descriptor_triple(parsed, sha)
        if triple:
            origin["document"] = triple
        return origin
    if schema_id in _family_schema_ids("otdp", "otdp-device-descriptor.schema.json"):
        origin = {"kind": "plugin", "basis": "descriptor-schema-id"}
        triple = _descriptor_triple(parsed, sha)
        if triple:
            origin["document"] = triple
        return origin
    if schema_id in _execution_schema_ids():
        return {"kind": "operator", "basis": "execution-doc-schema-id"}
    if _is_approval_document(parsed):
        return {"kind": "gateway", "basis": "gateway-approval-binding"}
    return {"kind": "operator", "basis": "unclassified-fallback"}


def _declared_version(parsed: dict[str, Any]) -> str | None:
    """The version a document declares for itself — legacy ``version``
    first, ``descriptor_version`` for full-form, the one precedence every
    serving site applies so they cannot disagree (narrow-fold row A). A
    NON-STRING value declares no version (narrow-fold row E): host state
    is never stringified into the wire — the version is omitted, per row
    4's rule."""
    for key in ("version", "descriptor_version"):
        value = parsed.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _descriptor_triple(parsed: dict[str, Any], sha: str) -> dict[str, str]:
    """The ``{id, version, sha256}`` ref triple for a plugin-classified
    document — the same key precedence ``_device_projection`` applies,
    through the one ``_declared_version`` helper. Final-fold row 4: a
    versionless (or non-string-version) descriptor serves NO fabricated
    version — the triple is empty and the origin omits ``document`` (the
    ref requires a version; the schema description states the rule)."""
    version = _declared_version(parsed)
    if version is None:
        return {}
    return {
        "id": str(parsed.get("id", sha)),
        "version": version,
        "sha256": sha,
    }


@lru_cache(maxsize=1)
def _execution_schema_ids() -> frozenset[str]:
    """The execution corpus's document schema ``$id`` set (the operator
    basis's family identity; manifest-derived like the OTDP set)."""
    root = active_contract_family("execution").parent
    try:
        candidates = sorted(root.glob("*/*.schema.json"))
    except OSError:  # pragma: no cover - a vanished corpus root
        return frozenset()
    ids: set[str] = set()
    for path in candidates:
        try:
            value = json.loads(path.read_text(encoding="utf-8")).get("$id", "")
        except (OSError, ValueError):
            continue
        if isinstance(value, str) and value:
            ids.add(value)
    return frozenset(ids)


def _device_conformance(
    device_id: Any,
    descriptor: dict[str, Any],
    *,
    acknowledged_pins: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """F4 (interface 0.1.1; CON-10's promised wire field): classify the
    stored OTDP pin ONCE and serve both consumers — the wire ``conformance``
    object (closed enums only; the VR-37 ``note`` stays server-side) and
    the VR-16 unacknowledged-mismatch warning. Presence rule: the field is
    served exactly when the descriptor row carries an ``otdp_version``
    pin — legacy pre-dialect rows omit it (R10), and malformed governance
    bytes omit it with the existing named log line (the read path never
    crashes on governance bytes; fail-closed belongs at admission)."""
    pin_value = descriptor.get("otdp_version")
    if not isinstance(pin_value, str) or not pin_value:
        return None
    try:
        pin = classify_descriptor_pin(pin_value)
    except StandardsError as exc:
        _LOG.error("device_conformance_unavailable: device %s — %s", device_id, exc)
        return None
    wire: dict[str, Any] = {
        "otdp_version": pin.otdp_version,
        "status": pin.status,
        "conformance": pin.conformance,
        "deprecated": bool(pin.deprecated),
    }
    acked = (acknowledged_pins or {}).get(str(device_id))
    wire["acknowledged"] = acked == pin.otdp_version
    if pin.conformance == "non-conforming" and wire["acknowledged"] is False:
        # The VR-16 warning channel, unchanged in semantics (R4: an ack
        # naming a different pin does not suppress the warning).
        _LOG.warning(
            "device_conformance_mismatch: device %s pins %s — %s",
            device_id,
            pin.otdp_version,
            pin.note,
        )
    return wire


def append_bench_event(
    store: Store,
    kind: str,
    bench_id: str,
    run_id: str | None,
    evidence: dict[str, Any] | None = None,
    *,
    keep: int | None,
    now_iso: Callable[[], str],
) -> None:
    """Append one bench-stream event and apply retention (Task 6).

    Shared by the seam (main-thread store) and the run worker (its own
    thread-affine store) so both writers produce the identical envelope
    under the same seven-kind fence. ``keep`` is the per-stream retention
    window; ``None`` appends untrimmed — the next seam-side emit re-trims.

    D4 (interface-errata slice): the emitted ``evidence`` is ALWAYS the
    contract's closed ``{id, version, sha256}`` document ref — an omitted
    evidence resolves to the run's binding document or the commissioned
    bench configuration, and an explicit dict must already be the closed
    ref shape (the ``authority_changed`` takeovers and the change-target
    refs pass theirs). Free-form operational context has no wire channel;
    emitters log it server-side.
    """
    if kind not in Operations.EVENT_KINDS:
        raise ValueError(f"unknown event kind {kind!r}")
    # Stream naming: "bench.{bench_id}" — the dot form is the one the
    # vendored event def's stream_id pattern (^[a-z][a-z0-9_.-]*$)
    # admits; the colon form was a live contract violation (fix wave).
    stream_id = f"bench.{bench_id}"
    if evidence is None:
        evidence = _resolve_event_evidence(store, bench_id, run_id)
    envelope = {
        "stream_id": stream_id,
        "at": now_iso(),
        "kind": kind,
        "run_id": run_id,
        "evidence": evidence,
    }
    store.append_event(stream_id, envelope)
    if keep is not None:
        store.trim_stream(stream_id, keep)


class Operations:
    EVENT_KINDS = {
        "run_changed",
        "lease_changed",
        "bench_changed",
        "trip",
        "authority_changed",
        "registry_status_changed",
        "evidence_gap",
    }

    # The three admin change kinds (contract §9); submit rejects others.
    CHANGE_KINDS = frozenset({"package_admission", "configuration_activation", "trip_reset"})

    def __init__(
        self,
        store: Store,
        content: ContentStore,
        *,
        validator: SeamValidator,
        gateway_id: str,
        limits: dict[str, int],
        worker: RunWorker | None = None,
        now_iso: Callable[[], str] | None = None,
        issuer_secret: bytes | None = None,
        now_epoch: Callable[[], int] | None = None,
        registry_session: RegistrySession | None = None,
        contracts: Path = _CONTRACTS,
    ) -> None:
        self._store = store
        self._content = content
        # D8: vendored-corpus input admission — every public method validates
        # its payload (built from its own kwargs) as the first statement after
        # require_permission; shape/type violations are ``invalid_request``.
        self._validator = validator
        self._gateway_id = gateway_id
        self._limits = limits
        self._worker = worker
        self._now_iso = now_iso if now_iso is not None else SystemClock().now_iso
        # Approval-issuer wiring (Task 7): the test issuer's secret and the
        # epoch clock token validation reads. A ``None`` secret disables
        # approval verification entirely (fail-closed ``not_ready``);
        # production deployment config is the WP08 surface.
        self._issuer_secret = issuer_secret
        self._now_epoch = now_epoch if now_epoch is not None else _default_now_epoch
        # Fixture resolver session (WP08 Task 7): the local registry surface
        # the two registry change kinds dispatch through. ``None`` keeps the
        # WP07 fail-closed posture — both kinds record ``failed``/
        # ``not_ready`` instead of fabricating registry work.
        self._registry_session = registry_session
        #: The composition-resolved execution corpus directory (issue #260):
        #: ``create_app`` passes the directory it resolved ONCE (the
        #: compose-once, thread-everywhere rule — the seam never re-resolves).
        #: The runnability pre-check classifies against it and floors runs
        #: with its cross-constraint row.
        self._contracts = contracts
        #: Issue #422 inc3 (§3.1, F4 fold): the stop-in-progress flag. The
        #: supervision decision sets it under the WRITE GATE before reading
        #: live states; ``run_start`` checks it at the top (also under the
        #: gate, which every transport already holds for mutating calls) and
        #: refuses typed ``stop_in_progress:`` — set-then-check, so a run
        #: accepted mid-decision can never be silently abandoned under an
        #: accepted verdict.
        self._stop_in_progress = False

    def begin_stop(self) -> None:
        """Set the stop-in-progress flag (called under the write gate by
        the supervision surface's stop window)."""
        self._stop_in_progress = True

    def end_stop(self) -> None:
        """Clear the flag without acting (the L13 arm's round reset;
        production never resets — the flag's life is the stop's)."""
        self._stop_in_progress = False

    # --- observe -------------------------------------------------------------

    def gateway_info(self, identity: Identity) -> dict[str, Any]:
        require_permission(identity, "observe")
        self._validator.validate("gateway_info", {})
        return {
            "gateway_id": self._gateway_id,
            # The derived active interface version (issue #221): the same
            # corpus directory the seam validator builds from names the
            # version — one bump, one manifest edit, both surfaces together.
            "interface_version": VENDORED_INTERFACE_VERSION,
            "mcp_version": "2026-07-28",
            "limits": dict(self._limits),
        }

    def bench_list(self, identity: Identity, *, limit: int, cursor: str | None) -> dict[str, Any]:
        """One bench page as the contract ``data`` object (interface 0.1.1
        row 3): the seam emits the effective ``limit`` beside the page —
        one emission site shared by both adapters, which stop constructing
        the page object and pass this dict through (A13)."""
        require_permission(identity, "observe")
        self._validator.validate("bench_list", {"limit": limit, "cursor": cursor})
        _require_integer_page_limit("bench_list", limit)
        offset = self._cursor_offset(identity.principal, cursor, "benches")
        rows, has_more = self._store.list_benches(limit=limit, offset=offset)
        items = [self._bench_projection(row) for row in rows]
        next_cursor = (
            encode_cursor("benches", str(offset + len(items)), identity.principal)
            if has_more
            else None
        )
        return {"items": items, "next_cursor": next_cursor, "limit": limit}

    def bench_get(self, identity: Identity, bench_id: str) -> dict[str, Any]:
        require_permission(identity, "observe")
        self._validator.validate("bench_get", {"bench_id": bench_id})
        row = self._store.get_bench(bench_id)
        if row is None:
            raise errors.OperationFailure(errors.failure("not_found", f"bench {bench_id}"))
        return self._bench_projection(row)

    def device_list(
        self, identity: Identity, bench_id: str, *, limit: int, cursor: str | None
    ) -> dict[str, Any]:
        """One device page as the contract ``data`` object, with the
        effective-limit echo (interface 0.1.1 row 3; one seam site)."""
        require_permission(identity, "observe")
        self._validator.validate(
            "device_list",
            {
                "bench_id": bench_id,
                "limit": limit,
                "cursor": cursor,
            },
        )
        _require_integer_page_limit("device_list", limit)
        stream = f"devices:{bench_id}"
        offset = self._cursor_offset(identity.principal, cursor, stream)
        rows, has_more = self._store.list_devices(bench_id, limit=limit, offset=offset)
        if not rows and self._store.get_bench(bench_id) is None:
            raise errors.OperationFailure(errors.failure("not_found", f"bench {bench_id}"))
        items = [self._device_projection(row) for row in rows]
        next_cursor = (
            encode_cursor(stream, str(offset + len(items)), identity.principal)
            if has_more
            else None
        )
        return {"items": items, "next_cursor": next_cursor, "limit": limit}

    def device_get(self, identity: Identity, bench_id: str, device_id: str) -> dict[str, Any]:
        require_permission(identity, "observe")
        self._validator.validate(
            "device_get",
            {
                "bench_id": bench_id,
                "device_id": device_id,
            },
        )
        row = self._store.get_device(device_id)
        if row is None or row["bench_id"] != bench_id:
            raise errors.OperationFailure(
                errors.failure("not_found", f"device {device_id} on {bench_id}")
            )
        return self._device_projection(row)

    def document_get(self, identity: Identity, sha256: str) -> dict[str, Any]:
        require_permission(identity, "observe")
        self._validator.validate("document_get", {"sha256": sha256})
        doc = self._content.get_document(sha256)
        if doc is None:
            raise errors.OperationFailure(errors.failure("not_found", f"document {sha256}"))
        return {
            # Narrow-fold row A: the top-level ref and the origin triple
            # read ONE declared version (the shared precedence helper) —
            # the two sites cannot disagree, and a versionless descriptor
            # omits the key here too instead of fabricating "1".
            "document": {
                "id": str(doc["content"].get("id", sha256)),
                **(
                    {"version": version}
                    if (version := _declared_version(doc["content"])) is not None
                    else {}
                ),
                "sha256": sha256,
            },
            "schema_id": doc["schema_id"],
            "content": doc["content"],
            "original_utf8_base64": base64.b64encode(doc["raw_bytes"]).decode(),
            # Row 5 (interface 0.1.1): the content-origin twin, built
            # unconditionally by this one emission site — there is no
            # silent marker-less success path.
            "origin": _document_origin(self._store, doc, sha256),
        }

    def artifact_read(
        self, identity: Identity, artifact_id: str, offset: int, length: int
    ) -> dict[str, Any]:
        require_permission(identity, "observe")
        # Offset floor at the SEAM (final-fix wave): a negative offset must
        # never reach the store's Python slicing (wrong-window tail bytes);
        # flooring here makes both adapters correct by construction. D8/D11
        # ordering: the floor stays clamp-not-reject for a negative INTEGER
        # (the pinned behavior), while a non-integer offset falls through to
        # the validator below (invalid_request) instead of raising here.
        if isinstance(offset, int) and not isinstance(offset, bool) and offset < 0:
            offset = 0
        self._validator.validate(
            "artifact_read",
            {
                "artifact_id": artifact_id,
                "offset": offset,
                "length": length,
            },
        )
        try:
            chunk = self._content.artifact_chunk(artifact_id, offset, length)
        except KeyError:
            raise errors.OperationFailure(
                errors.failure("not_found", f"artifact {artifact_id}")
            ) from None
        except ValueError as invalid:
            # D11: the §8 letter's "offsets beyond size fail" — a window that
            # cannot exist in this artifact is a bad request, not a missing
            # artifact (the caller already holds its size from any chunk).
            raise errors.OperationFailure(errors.failure("invalid_request", str(invalid))) from None
        return {
            "artifact_id": chunk["artifact_id"],
            "offset": chunk["offset"],
            "bytes": chunk["bytes"],
            "total_bytes": chunk["total_bytes"],
            "sha256": chunk["sha256"],
            "base64": base64.b64encode(chunk["data"]).decode(),
            "eof": chunk["eof"],
        }

    def evidence_get(self, identity: Identity, evidence_id: str) -> dict[str, Any]:
        require_permission(identity, "observe")
        self._validator.validate("evidence_get", {"evidence_id": evidence_id})
        row = self._content.get_evidence(evidence_id)
        if row is None:
            raise errors.OperationFailure(errors.failure("not_found", f"evidence {evidence_id}"))
        return {
            "evidence_id": row["evidence_id"],
            "kind": row["kind"],
            "content_ref": row["content_ref"],
            "artifact_id": row["artifact_id"],
        }

    def events_get(
        self, identity: Identity, bench_id: str, *, after: str | None, limit: int
    ) -> dict[str, Any]:
        """Bench event stream read (observe): principal-bound cursor
        paging with honest watermarks. A cursor the retention window has
        overtaken is ``event_gap`` carrying the retained watermarks in
        ``details`` (§7/§10: the raise preempts the response, so the
        watermarks the caller needs to rejoin the stream ride the failure)
        — never a silent truncation."""
        require_permission(identity, "observe")
        self._validator.validate(
            "events_get",
            {
                "bench_id": bench_id,
                "after": after,
                "limit": limit,
            },
        )
        _require_integer_page_limit("events_get", limit)
        stream = f"bench.{bench_id}"
        oldest, current = self._store.stream_watermarks(stream)
        if oldest is None and self._store.get_bench(bench_id) is None:
            raise errors.OperationFailure(errors.failure("not_found", f"bench {bench_id}"))
        after_sequence: str | None = None
        if after is not None:
            decoded = decode_cursor(after, identity.principal)
            if decoded is None or decoded[0] != stream:
                raise errors.OperationFailure(
                    errors.failure("invalid_request", "cursor does not address this stream")
                )
            try:
                after_int = int(decoded[1])
            except ValueError:
                raise errors.OperationFailure(
                    errors.failure("invalid_request", "cursor sequence is not numeric")
                ) from None
            if oldest is not None and after_int < int(oldest) - 1:
                # §7 events paragraph: retention overtake is event_gap, with
                # the retained watermarks in details (§10) — the raise
                # preempts the response, so the rejoin point must ride the
                # failure itself; cursor_expired has no emitting path by
                # construction.
                raise errors.OperationFailure(
                    errors.failure(
                        "event_gap",
                        f"retention overtook sequence {decoded[1]}",
                        stream_id=stream,
                        oldest_sequence=oldest or "0",
                        current_sequence=current or "0",
                    )
                )
            after_sequence = decoded[1]
        events = self._store.read_events_after(stream, after_sequence, limit)
        cursor = (
            encode_cursor(stream, str(int(events[-1]["sequence"])), identity.principal)
            if events
            else (after or encode_cursor(stream, "0", identity.principal))
        )
        return {
            "events": events,
            "cursor": cursor,
            "stream_id": stream,
            "oldest_sequence": oldest or "0",
            "current_sequence": current or "0",
            # Interface 0.1.1 row 3: the effective-limit echo, emitted at
            # the seam (the adapter clamp already happened; ``limit`` here
            # IS the effective value).
            "limit": limit,
        }

    # --- control: runs ---------------------------------------------------------

    def run_check(
        self, identity: Identity, bench_id: str, binding_ref: dict[str, Any]
    ) -> dict[str, Any]:
        """Advisory preflight (interface/0.1.1 run_check): does the stored
        binding document name this bench, and are its pinned documents
        present? No reservation, no device I/O; never an admission token."""
        require_permission(identity, "control")
        self._validator.validate(
            "run_check",
            {
                "bench_id": bench_id,
                "binding_ref": binding_ref,
            },
        )
        bench = self._store.get_bench(bench_id)
        if bench is None:
            raise errors.OperationFailure(errors.failure("not_found", f"bench {bench_id}"))
        findings: list[dict[str, str]] = []
        sha = str(binding_ref.get("sha256", ""))
        document = self._content.get_document(sha) if sha else None
        if document is None:
            findings.append(
                {
                    "field": "binding_ref.sha256",
                    "reason": f"binding document {sha} is not stored",
                }
            )
        else:
            binding = document["content"]
            named = str(binding.get("bench", {}).get("id", ""))
            if named != bench_id:
                findings.append(
                    {
                        "field": "binding.bench.id",
                        "reason": f"binding names bench {named!r}, not {bench_id!r}",
                    }
                )
            for logical in ("procedure", "bench", "policy", "commissioning"):
                # package_lock is pinned by the binding but deliberately not
                # admitted to the content store (bootstrap contract); the
                # spooling build_run (Task 8) resolves it from disk.
                pin = binding.get(logical)
                if not isinstance(pin, dict):
                    findings.append({"field": f"binding.{logical}", "reason": "pin is missing"})
                    continue
                pin_sha = str(pin.get("sha256", ""))
                if not self._content.get_document(pin_sha):
                    findings.append(
                        {
                            "field": f"binding.{logical}.sha256",
                            "reason": f"pinned document {pin_sha} is not stored",
                        }
                    )
        result: dict[str, Any] = {
            "valid": not findings,
            # Report the same canonical authority the run_start fence reads.
            "generation": self._store.current_generation(bench_id),
            "findings": findings,
        }
        if document is not None:
            # D2 leg 2 (interface 0.1.1): the origin twin of the checked
            # binding document — the same pure derivation as document_get,
            # applied to the row this body already fetched. An unstored
            # binding has no row to derive from; the optional field is
            # absent, never fabricated.
            result["origin"] = _document_origin(self._store, document, sha)
        return result

    def run_start(
        self,
        identity: Identity,
        bench_id: str,
        request_id: str,
        binding_ref: dict[str, Any],
        expected_generation: int,
        lease_id: str | None,
    ) -> dict[str, Any]:
        """Accept a run and enqueue it; returns the contract ``run`` in state
        ``accepted`` (202-accept semantics).

        §5 pre-checks (D9, spec Decision 3) run synchronously BEFORE the
        request key is written: a bench with a live run conflicts (no queue
        waits for control), and the binding document's own ``request_id``
        must match the §9 request id. §9 idempotency stays ahead of both:
        the key is scoped to principal + operation + request id, the request
        body is the binding pin — a replay returns the original run and
        NEVER enqueues again (even while that run keeps the bench busy);
        the same key with a different binding is a conflict. ``lease_id``
        names a pre-held ACTIVE lease and asserts commissioned takeover of
        the bench (D12): it is validated and CONSUMED inside the §5
        pre-check flow — resolution, bench identity, expiry and §6
        owner-or-admin holder identity — so a run only ever reaches
        acceptance behind a real validated lease, and the run row's
        ``authority='lease'`` is exactly that evidence.
        """
        require_permission(identity, "control")
        if self._stop_in_progress:
            # Issue #422 inc3 (§3.1): a stop decision is in flight — no new
            # runs are accepted until it completes. Typed, under the same
            # write gate the decision holds: set-then-check closes the
            # TOCTOU where a start accepted mid-decision would be abandoned
            # under an accepted verdict.
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    "stop_in_progress: a gateway stop decision is in flight;"
                    " no new runs are accepted until it completes",
                )
            )
        self._validator.validate(
            "run_start",
            {
                "bench_id": bench_id,
                "request_id": request_id,
                "binding_ref": binding_ref,
                "expected_generation": expected_generation,
                "lease_id": lease_id,
            },
        )
        if self._store.get_bench(bench_id) is None:
            raise errors.OperationFailure(errors.failure("not_found", f"bench {bench_id}"))
        # Decision 4: the generations table is the canonical authority — the
        # bench row's copy can lag a bare bump until Task 7 syncs them.
        generation = self._store.current_generation(bench_id)
        if expected_generation != generation:
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"bench {bench_id} is at generation {generation}, not {expected_generation}",
                    current_revision=generation,
                )
            )
        if self._worker is None:
            raise errors.OperationFailure(
                errors.failure("not_ready", "no run worker is configured on this gateway")
            )
        now = self._now_iso()
        run_id = f"run-{uuid.uuid4().hex[:16]}"
        key = scoped_request_key(identity.principal, "run_start", request_id)
        # The idempotent request body is the whole binding pin: any change to
        # id, version OR digest is a different body (same key → conflict).
        body_sha = hashlib.sha256(
            json.dumps(binding_ref, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        # §9 replay beats §5 contention: resolve an already-filed request
        # BEFORE the busy/binding pre-checks, so a retry of the same
        # request id while its run is active still returns that run. The
        # peek writes nothing; accept_request below remains the atomic
        # authority for any race the peek cannot see.
        filed = self._store.find_request(key)
        if filed is not None:
            if filed["body_sha256"] != body_sha:
                raise errors.OperationFailure(
                    errors.failure(
                        "conflict",
                        f"request_id {request_id!r} reused with a different binding",
                    )
                )
            return self._run_projection(str(filed["run_id"]))  # replay: never enqueue
        # Per-bench in-flight record (ADR 0395 Reservation), written before the
        # gate and the run row: a process killed mid-admission leaves it for
        # startup recovery. It is recovery evidence, not a lock — the busy-run
        # oracle and the generation fence still arbitrate contention.
        token = f"ctrl-{uuid.uuid4().hex[:16]}"
        self._store.reserve_control(bench_id, token, "run_start", None, now)
        try:
            self._assert_bench_acceptable(bench_id, binding_ref, request_id, identity, lease_id)
            try:
                accepted = self._store.accept_request(key, body_sha, run_id, now)
            except Conflict:
                raise errors.OperationFailure(
                    errors.failure(
                        "conflict", f"request_id {request_id!r} reused with a different binding"
                    )
                ) from None
            if accepted.outcome == "duplicate":
                return self._run_projection(accepted.run_id)  # replay: never enqueue
            self._store.create_run(
                run_id,
                binding={
                    "id": str(binding_ref.get("id", "")),
                    "version": str(binding_ref.get("version", "")),
                    # The TRUE document ref as the caller supplied it — the
                    # binding document's own content-store digest (D4,
                    # interface-errata slice: run-scoped events pin this ref,
                    # and the recovery-path terminal record receives the same
                    # digest the normal path records). The §9 idempotency pin
                    # is a different digest and lives in the requests table.
                    "sha256": str(binding_ref.get("sha256", "")),
                },
                principal_id=identity.principal,
                now=now,
            )
            self._store.put_run_state(run_id, bench_id, "accepted", now)
        finally:
            self._store.release_control(token)
        # D12 lease-authority: a named lease can only reach this point
        # through the validated, consumed takeover path inside
        # _assert_bench_acceptable — authority "lease" is evidence a real
        # lease was presented (never an unvalidated string).
        self._store.set_run_authority(run_id, "lease" if lease_id is not None else "gateway")
        if lease_id is not None:
            # The commissioned handoff, made durable on the bench stream:
            # manual lease authority passed to the run, pinned to the
            # binding document that commissioned it. The event def's
            # evidence is a CLOSED {id, version, sha256} ref, so the
            # binding pin — not a free-form dict — is the payload.
            self._emit(
                "authority_changed",
                bench_id,
                run_id,
                evidence={
                    "id": str(binding_ref.get("id", "")),
                    "version": str(binding_ref.get("version", "")),
                    "sha256": str(binding_ref.get("sha256", "")),
                },
            )
        # Read the projection BEFORE submitting: the worker races this call
        # to flip the state to "running", and 202 semantics return "accepted".
        projection = self._run_projection(run_id)
        self._worker.submit(run_id, identity.principal, binding_ref, bench_id)
        self._emit("run_changed", bench_id, run_id)
        return projection

    def run_get(self, identity: Identity, run_id: str) -> dict[str, Any]:
        # Catalog authority (operation-catalog.json declares run_get observe,
        # interface/0.1.0): the read tier, with control/admin admitted via
        # the hierarchy — the Task 10 parity ledger's tier-drift fix.
        require_permission(identity, "observe")
        self._validator.validate("run_get", {"run_id": run_id})
        return self._run_projection(run_id)

    def run_find(self, identity: Identity, request_id: str) -> dict[str, Any]:
        """§9: the lookup is principal-scoped — replaying another
        principal's request id can never discover their runs."""
        require_permission(identity, "control")
        self._validator.validate("run_find", {"request_id": request_id})
        key = scoped_request_key(identity.principal, "run_start", request_id)
        request = self._store.find_request(key)
        if request is None:
            raise errors.OperationFailure(
                errors.failure("not_found", f"no run accepted for request {request_id!r}")
            )
        return self._run_projection(str(request["run_id"]))

    def run_cancel(
        self, identity: Identity, run_id: str, request_id: str, reason: str
    ) -> dict[str, Any]:
        """Request cancellation, honoured by the coordinator at its next
        monitor tick while the body is still dispatchable (§5: cancellation
        never suppresses the safe transition). The coordinator API takes
        run and principal only — this wraps it and records the caller's
        reason and request id in the run_changed event.

        §6 owner scoping (final-fix wave): the control tier alone is not
        authority over someone else's run — a control-tier principal may
        cancel only runs they own; the admin tier may cancel any run."""
        require_permission(identity, "control")
        self._validator.validate(
            "run_cancel",
            {
                "run_id": run_id,
                "request_id": request_id,
                "reason": reason,
            },
        )
        run = self._store.get_run(run_id)
        if run is None:
            raise errors.OperationFailure(errors.failure("not_found", f"run {run_id}"))
        if not is_owner_or_admin(identity, str(run["principal_id"])):
            raise errors.OperationFailure(
                errors.failure(
                    "forbidden", f"run {run_id} belongs to principal {run['principal_id']!r}"
                )
            )
        if self._worker is not None:
            self._worker.cancel(run_id, identity.principal)
        state = self._store.get_run_state(run_id)
        if state is not None:
            # A run row without a queue state has no bench to name; a
            # bench-less event would mint a junk ``bench:`` stream.
            # D4 (interface-errata slice): the wire event pins the run's
            # binding document; the caller's reason and request id are
            # operational context — §9 tombstones and the gateway log own
            # them, the closed event def has no channel.
            _LOG.info(
                "run_cancel run_id=%s request_id=%s reason=%s",
                run_id,
                request_id,
                reason,
            )
            self._emit("run_changed", state["bench_id"], run_id)
        return self._run_projection(run_id)

    # --- control: leases --------------------------------------------------------

    def lease_create(
        self,
        identity: Identity,
        bench_id: str,
        request_id: str,
        expected_generation: int,
        duration_ms: int,
    ) -> dict[str, Any]:
        """Mint a bench lease (holder = principal; fencing sequence from the
        store's per-bench authority). The lease id is derived from the §9
        scoped key, so one request id names one lease identity; renewal
        re-issues the SAME id at a new sequence."""
        require_permission(identity, "control")
        self._validator.validate(
            "lease_create",
            {
                "bench_id": bench_id,
                "request_id": request_id,
                "expected_generation": expected_generation,
                "duration_ms": duration_ms,
            },
        )
        bench = self._store.get_bench(bench_id)
        if bench is None:
            raise errors.OperationFailure(errors.failure("not_found", f"bench {bench_id}"))
        # Same canonical fence as run_start (Decision 4).
        generation = self._store.current_generation(bench_id)
        if expected_generation != generation:
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"bench {bench_id} is at generation {generation}, not {expected_generation}",
                    current_revision=generation,
                )
            )
        # §6 (D13 batch B): "The core rejects conflicts with existing manual
        # or gateway-owned authority." A live run (the §5 busy oracle) or a
        # live lease (expiry-aware, the ``_live_lease`` idiom) owns the
        # bench — minting a second manual authority on it is a conflict.
        # This also closes the D12-disclosed consume→reserve window: an
        # unrelated lease_create landing between a takeover's lease
        # consumption and the worker's reservation now finds the takeover
        # run live and is refused, instead of bench_busy-ing the run into
        # the poison guard.
        for row in self._store.list_run_states(bench_id):
            if row["state"] in LIVE_RUN_STATES:
                raise errors.OperationFailure(
                    errors.failure(
                        "conflict",
                        f"bench {bench_id} is busy with run {row['run_id']} (state {row['state']})",
                    )
                )
        live = self._live_lease(bench_id)
        if live is not None:
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"bench {bench_id} already holds active lease {live.lease_id}",
                )
            )
        now = self._now_iso()
        lease_id = (
            f"lease-{scoped_request_key(identity.principal, 'lease_create', request_id)[:16]}"
        )
        lease = self._store.next_lease(
            bench_id,
            lease_id,
            holder=identity.principal,
            expires_at=_iso_plus_ms(now, duration_ms),
        )
        _LOG.info(
            "lease_created bench=%s lease=%s request_id=%s",
            bench_id,
            lease.lease_id,
            request_id,
        )
        self._emit("lease_changed", bench_id, None)
        return self._lease_projection(lease)

    def lease_renew(
        self,
        identity: Identity,
        lease_id: str,
        request_id: str,
        sequence: int,
        duration_ms: int,
    ) -> dict[str, Any]:
        """Re-issue a lease's expiry at a new fencing sequence. §6 renewal
        semantics (D13 batch B): same holder only until Task 7 reads the
        commissioning doc for takeover roles; a stale sequence is a conflict
        (the caller's lease view is fenced); a LATE renewal cannot revive an
        expired lease (expired means expired — ``not_found`` at the seam
        clock, the ``_live_lease`` oracle); and a duplicate request returns
        the SAME renewal, not an extra extension (§9 request keys, the
        run_start/change_submit idiom: principal + operation + request id,
        body = the renewal's own input; a different body under the key is a
        conflict). The replay peek precedes validation — a late replay of a
        performed renewal still answers with the lease's current state.
        The key is filed BEFORE the successor mint, so a crash between them
        leaves a replay answering the un-extended state (detectable: the
        sequence is unchanged); filing after would double-extend on crash,
        the worse failure."""
        require_permission(identity, "control")
        self._validator.validate(
            "lease_renew",
            {
                "lease_id": lease_id,
                "request_id": request_id,
                "sequence": sequence,
                "duration_ms": duration_ms,
            },
        )
        key = scoped_request_key(identity.principal, "lease_renew", request_id)
        body_sha = hashlib.sha256(
            json.dumps([lease_id, sequence, duration_ms], separators=(",", ":")).encode()
        ).hexdigest()
        # §9 replay beats §6 validation (the run_start ordering): an
        # already-filed renewal answers with the lease's current state —
        # the retained resource status, never a second extension.
        filed = self._store.find_request(key)
        if filed is not None:
            if filed["body_sha256"] != body_sha:
                raise errors.OperationFailure(
                    errors.failure(
                        "conflict",
                        f"request_id {request_id!r} reused with a different renewal",
                    )
                )
            replayed = self._find_lease(lease_id)
            if replayed is None:
                raise errors.OperationFailure(errors.failure("not_found", f"lease {lease_id}"))
            return self._lease_projection(replayed)
        lease = self._find_lease(lease_id)
        if lease is None or lease.state != "active":
            raise errors.OperationFailure(errors.failure("not_found", f"lease {lease_id}"))
        expiry = _parse_utc(lease.expires_at)
        now_moment = _parse_utc(self._now_iso())
        if expiry is None or now_moment is None:
            # A corrupt row/stamp is not an expiry claim: fail closed the
            # way _assert_bench_acceptable does — never fabricate a deadline
            # a renewal could ride.
            raise errors.OperationFailure(
                errors.failure(
                    "not_found",
                    f"lease {lease_id} expiry {lease.expires_at!r} is not a parseable timestamp",
                )
            )
        if now_moment >= expiry:
            # §6: "A late renewal cannot revive an expired lease." The
            # expired-unreleased row names no live authority — the same
            # not_found family the takeover path uses for expired leases.
            raise errors.OperationFailure(
                errors.failure("not_found", f"lease {lease_id} expired at {lease.expires_at}")
            )
        if lease.holder != identity.principal:
            raise errors.OperationFailure(
                errors.failure("forbidden", "only the lease holder may renew")
            )
        if lease.sequence != sequence:
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"lease {lease_id} is at sequence {lease.sequence}, not {sequence}",
                )
            )
        now = self._now_iso()
        try:
            self._store.accept_request(key, body_sha, lease.lease_id, now)
        except Conflict:
            raise errors.OperationFailure(
                errors.failure(
                    "conflict", f"request_id {request_id!r} reused with a different renewal"
                )
            ) from None
        successor = self._store.next_lease(
            lease.bench_id,
            lease.lease_id,
            holder=lease.holder,
            expires_at=_iso_plus_ms(now, duration_ms),
        )
        self._store.release_lease(lease.bench_id, lease.sequence, now)
        _LOG.info(
            "lease_renewed bench=%s lease=%s request_id=%s sequence=%s",
            lease.bench_id,
            lease.lease_id,
            request_id,
            successor.sequence,
        )
        self._emit("lease_changed", lease.bench_id, None)
        return self._lease_projection(successor)

    def lease_release(
        self, identity: Identity, lease_id: str, request_id: str, reason: str
    ) -> dict[str, Any]:
        """Release a lease. Releasing during a live run needs no special
        code here: the WP05 monitor already ends the body as ``cancelled``
        on lease loss at its next tick."""
        require_permission(identity, "control")
        self._validator.validate(
            "lease_release",
            {
                "lease_id": lease_id,
                "request_id": request_id,
                "reason": reason,
            },
        )
        lease = self._find_lease(lease_id)
        if lease is None:
            raise errors.OperationFailure(errors.failure("not_found", f"lease {lease_id}"))
        if lease.holder != identity.principal:
            raise errors.OperationFailure(
                errors.failure("forbidden", "only the lease holder may release")
            )
        try:
            self._store.release_lease(lease.bench_id, lease.sequence, self._now_iso())
        except LeaseNotActive:
            raise errors.OperationFailure(
                errors.failure("not_found", f"lease {lease_id} is not active")
            ) from None
        _LOG.info(
            "lease_released bench=%s lease=%s request_id=%s reason=%s",
            lease.bench_id,
            lease.lease_id,
            request_id,
            reason,
        )
        self._emit("lease_changed", lease.bench_id, None)
        # D12: releasing manual authority is an authority transition too.
        # The event def's evidence is a CLOSED {id, version, sha256} ref, so
        # the emit pins the commissioned bench configuration — the same
        # ref the bench projection serves — with no run attached.
        bench = self._store.get_bench(lease.bench_id)
        if bench is not None:
            self._emit(
                "authority_changed",
                lease.bench_id,
                None,
                evidence=self._bench_projection(bench)["configuration"],
            )
        return self._lease_projection(replace(lease, state="released"))

    # --- admin: two-phase changes (Task 7) --------------------------------------

    def change_submit(
        self,
        identity: Identity,
        request_id: str,
        bench_id: str,
        kind: str,
        target_ref: dict[str, Any],
        expected_generation: int,
        reason: str,
    ) -> dict[str, Any]:
        """Phase 1 (contract §9): record a proposed change, nothing else.

        No fence fires here — a proposal made against a stale generation
        view is simply a change that can never apply; the fence belongs to
        ``change_apply``. §9 idempotency: the scoped key is principal +
        operation + request id and the request body is the whole change
        candidate — a replay returns the original change; the same key with
        a different candidate is a conflict.
        """
        require_permission(identity, "admin")
        self._validator.validate(
            "change_submit",
            {
                "request_id": request_id,
                "bench_id": bench_id,
                "kind": kind,
                "target_ref": target_ref,
                "expected_generation": expected_generation,
                "reason": reason,
            },
        )
        if kind not in self.CHANGE_KINDS:
            raise errors.OperationFailure(
                errors.failure("invalid_request", f"unknown change kind {kind!r}")
            )
        if self._store.get_bench(bench_id) is None:
            raise errors.OperationFailure(errors.failure("not_found", f"bench {bench_id}"))
        now = self._now_iso()
        change_id = f"chg-{uuid.uuid4().hex[:16]}"
        key = scoped_request_key(identity.principal, "change_submit", request_id)
        body_sha = hashlib.sha256(
            json.dumps(
                [bench_id, kind, target_ref, expected_generation, reason],
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        try:
            accepted = self._store.accept_request(key, body_sha, change_id, now)
        except Conflict:
            raise errors.OperationFailure(
                errors.failure(
                    "conflict", f"request_id {request_id!r} reused with a different change"
                )
            ) from None
        if accepted.outcome == "duplicate":
            return self._change_projection(str(accepted.run_id))
        self._store.put_change(
            change_id,
            bench_id,
            kind,
            json.dumps(target_ref, sort_keys=True, separators=(",", ":")),
            expected_generation,
            reason,
            now,
        )
        return self._change_projection(change_id)

    def change_apply(
        self,
        identity: Identity,
        request_id: str,
        change_id: str,
        expected_generation: int,
        approval_ref: dict[str, Any],
        approver_token: str | None = None,
    ) -> dict[str, Any]:
        """Phase 2: verify the independent approval, then apply once.

        The order is load-bearing: permission, the change record, the
        approval (the approver is authenticated independently of the
        applier's admin identity), the two-phase state check, the canonical
        generation fences, the per-kind checks — only then the commit
        (bump + bench-row refresh + ``applied`` + event). Every decided
        failure records ``failed``; an undecided crash records ``unknown``
        and surfaces as ``unavailable`` (uncertainty is never erased).
        Recording happens only while the change is still ``proposed``: a
        terminal record (``applied``, ``failed``, ``unknown``) is never
        rewritten, so a re-apply attempt on a decided or undecided change
        answers ``conflict`` and leaves the record — and its audit
        reasons — exactly as the first outcome left them. Under two
        concurrent appliers this holds structurally, not by the checks
        above: the outcome write is state-conditional and the commit's
        bump is a compare-and-swap on the verified generation, so the
        loser is refused at the bump and cannot rewrite the winner's
        record (the G4 foldref CAS — one bump, one terminal record, no
        gate required).
        """
        require_permission(identity, "admin")
        # The validated payload is the corpus's REST body for this route:
        # ``change_id`` is a path param the body schema does not declare.
        # ``approver_token`` rides the interface/0.1.0 errata body (D2):
        # validated whenever the adapter forwards it, and absent for a
        # corpus-literal body — ``None`` must never hit the string-typed
        # property, so the kwarg's optionality mirrors the catalog's.
        payload: dict[str, Any] = {
            "request_id": request_id,
            "expected_generation": expected_generation,
            "approval_ref": approval_ref,
        }
        if approver_token is not None:
            payload["approver_token"] = approver_token
        self._validator.validate("change_apply", payload)
        change = self._store.get_change(change_id)
        if change is None:
            raise errors.OperationFailure(errors.failure("not_found", f"change {change_id}"))
        bench_id = str(change["bench_id"])
        # Preserve the not_found and non-proposed answers for the TARGETED
        # record before the sibling-inhibition gate: a terminal target answers
        # its own conflict, never "inhibited by itself".
        if change["state"] != "proposed":
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"change {change_id} is {change['state']}, not proposed",
                )
            )
        # Change-inhibition gate: another unresolved change on this bench
        # refuses this apply BEFORE approval verification and BEFORE the
        # outcome-recording try, so an inhibited sibling stays proposed and
        # its approval is never re-verified under a refusal (ADR 0395).
        requested = self._requested_control("change_apply", bench_id)
        self._assert_change_control_available(
            bench_id, excluding_change_id=change_id, requested=requested
        )
        now = self._now_iso()
        # In-flight record BEFORE the effectful work: a process killed inside
        # the apply leaves this row, recovered as unknown at startup before
        # the next conflicting admission (ADR 0395 Reservation). It is
        # recovery evidence, not a lock: the generation CAS still arbitrates
        # two concurrent appliers.
        token = f"ctrl-{uuid.uuid4().hex[:16]}"
        self._store.reserve_control(bench_id, token, "change_apply", change_id, now)
        try:
            try:
                approver = self.verify_approval(
                    approval_ref,
                    change_id=change_id,
                    expected_generation=expected_generation,
                    approver_token=approver_token,
                )
                if approver.principal == identity.principal:
                    raise errors.OperationFailure(
                        errors.failure(
                            "forbidden",
                            "approval must be authenticated by a principal other than the applier",
                        )
                    )
                stored_generation = int(change["expected_generation"])
                if expected_generation != stored_generation:
                    raise errors.OperationFailure(
                        errors.failure(
                            "conflict",
                            f"change {change_id} was proposed at generation"
                            f" {stored_generation}, not {expected_generation}",
                        )
                    )
                current = self._store.current_generation(bench_id)
                if expected_generation != current:
                    raise errors.OperationFailure(
                        errors.failure(
                            "conflict",
                            f"bench {bench_id} is at generation {current},"
                            f" not {expected_generation}",
                        )
                    )
                self._dispatch_change(change, request_id, now, approver.principal)
            except errors.OperationFailure as fail:
                self._record_change_outcome(change_id, "failed", fail.failure.message, now)
                raise
            except BaseException as crash:
                self._record_change_outcome(
                    change_id,
                    "unknown",
                    f"apply crashed before a decision was recorded: {crash!r}",
                    now,
                )
                raise errors.OperationFailure(
                    errors.failure(
                        "unavailable",
                        f"change {change_id} apply did not complete; state is unknown",
                        # D13 retry honesty: re-entering change_apply on an
                        # unknown change is the two-phase ``conflict`` (the
                        # state is no longer proposed), so ``same_request`` lied
                        # about re-entry semantics. The truthful advice is
                        # ``never`` (contract §10: reconciliation/correction —
                        # change_get, then a NEW change if warranted).
                        retry="never",
                    )
                ) from crash
        finally:
            self._store.release_control(token)
        return self._change_projection(change_id)

    def change_get(self, identity: Identity, change_id: str) -> dict[str, Any]:
        """Admin-tier read of one change record in any state."""
        require_permission(identity, "admin")
        self._validator.validate("change_get", {"change_id": change_id})
        return self._change_projection(change_id)

    def change_reconcile(
        self,
        identity: Identity,
        request_id: str,
        change_id: str,
        reason: str,
        evidence_ref: dict[str, Any],
        approval_ref: dict[str, Any],
        approver_token: str,
    ) -> dict[str, Any]:
        """Release one terminal change's inhibition, explicitly and audit-linked.

        This is the only administrative mutation exempt from the control
        gate (it IS the release path). The order is load-bearing
        (ADR 0395 Accepted amendment): permission, the closed corpus body,
        the scoped idempotency key and canonical body digest FIRST; a
        matching stored row returns the original projection before any
        approval freshness is re-read, while the same key with another
        body is a conflict. A first request resolves the evidence through
        the content store, requires the change to be terminal, verifies an
        independently authenticated approval bound to the original ID, its
        terminal revision, the current bench generation, the affected
        scope and the evidence digest, then commits the idempotency key and
        the append-only row together. The original change state and reasons
        are never rewritten; only that change's blocker clears, and the
        next stable blocker still inhibits."""
        require_permission(identity, "admin")
        # ``change_id`` is a path param the corpus's REST body does not
        # declare (same shape as change_apply); the body is closed to
        # unknown fields, so validate exactly the body the route carries.
        self._validator.validate(
            "change_reconcile",
            {
                "request_id": request_id,
                "reason": reason,
                "evidence_ref": evidence_ref,
                "approval_ref": approval_ref,
                "approver_token": approver_token,
            },
        )
        key = scoped_request_key(identity.principal, "change_reconcile", request_id)
        body_sha = hashlib.sha256(
            json.dumps(
                [change_id, reason, evidence_ref, approval_ref, identity.principal],
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        existing = self._store.find_change_reconciliation(key)
        if existing is not None:
            if existing["body_sha256"] == body_sha:
                return self._change_projection(change_id)
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"request_id {request_id!r} reused with a different reconciliation",
                )
            )
        change = self._store.get_change(change_id)
        if change is None:
            raise errors.OperationFailure(errors.failure("not_found", f"change {change_id}"))
        if change["state"] not in ("failed", "unknown"):
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"change {change_id} is {change['state']}; only a terminal failed"
                    " or unknown change can be reconciled",
                )
            )
        evidence_sha = str(evidence_ref.get("sha256", ""))
        evidence = self._content.get_document(evidence_sha)
        if evidence is None:
            raise errors.OperationFailure(
                errors.failure("not_found", "evidence document not stored")
            )
        if hashlib.sha256(evidence["raw_bytes"]).hexdigest() != evidence_sha:
            raise errors.OperationFailure(
                errors.failure("forbidden", "evidence document bytes do not match its digest")
            )
        scope = self._reconciliation_scope(change)
        approver = self._verify_reconciliation_approval(
            approval_ref,
            change=change,
            evidence_ref=evidence_ref,
            reconciling_principal=identity.principal,
            scope=scope,
            approver_token=approver_token,
        )
        current = self._store.current_generation(str(change["bench_id"]))
        now = self._now_iso()
        try:
            self._store.reconcile_change(
                change_id,
                key,
                body_sha,
                reason,
                json.dumps(evidence_ref, sort_keys=True, separators=(",", ":")),
                identity.principal,
                approver.principal,
                now,
                expected_generation=current,
            )
        except Conflict:
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"change {change_id} could not be reconciled: a replay or a"
                    " concurrent writer won",
                )
            ) from None
        except ValueError as exc:
            raise errors.OperationFailure(errors.failure("conflict", str(exc))) from None
        _LOG.info(
            "change_reconcile change_id=%s request_id=%s reconciled_by=%s approver=%s scope=%s",
            change_id,
            request_id,
            identity.principal,
            approver.principal,
            scope,
        )
        return self._change_projection(change_id)

    def _reconciliation_scope(self, change: dict[str, Any]) -> list[list[str]]:
        """The scope an approval must prove to clear this change's blocker.

        The change's affected control when committed metadata proves it;
        the bench-wide token when it cannot (an opaque reference is never
        read as a narrow scope that would under-approve the release)."""
        known, tokens = self._affected_control(change)
        if not known:
            return [["bench", str(change["bench_id"])]]
        return [[kind, ident] for kind, ident in sorted(tokens)]

    def _verify_reconciliation_approval(
        self,
        approval_ref: dict[str, Any],
        *,
        change: dict[str, Any],
        evidence_ref: dict[str, Any],
        reconciling_principal: str,
        scope: list[list[str]],
        approver_token: str | None,
    ) -> Identity:
        """Authenticate the approval that authorizes a reconciliation.

        The stored document must bind the original change id, its terminal
        revision (state and updated_at), the current bench generation, the
        affected scope, the evidence digest and the reconciling principal;
        any mismatch, stale generation or unproven scope writes no release.
        The token authenticates the named approver independently, and that
        approver must differ from the reconciling principal (ADR 0395)."""
        sha = str(approval_ref.get("sha256", ""))
        doc = self._content.get_document(sha)
        if doc is None:
            raise errors.OperationFailure(
                errors.failure("not_found", "approval document not stored")
            )
        if hashlib.sha256(doc["raw_bytes"]).hexdigest() != sha:
            raise errors.OperationFailure(
                errors.failure("forbidden", "approval document bytes do not match its digest")
            )
        body = doc["content"]

        def _refuse(reason: str) -> errors.OperationFailure:
            return errors.OperationFailure(errors.failure("forbidden", reason))

        if body.get("change_id") != change["change_id"]:
            raise _refuse("approval does not bind this change")
        if (
            body.get("state") != change["state"]
            or body.get("updated_at") != change["updated_at"]
        ):
            raise _refuse("approval does not bind the change's terminal revision")
        current = self._store.current_generation(str(change["bench_id"]))
        if body.get("expected_generation") != current:
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"bench {change['bench_id']} is at generation {current},"
                    f" not the approved {body.get('expected_generation')}",
                )
            )
        if body.get("scope") != scope:
            raise _refuse("approval does not prove the affected scope")
        if body.get("evidence_ref") != evidence_ref:
            raise _refuse("approval does not bind the evidence digest")
        if body.get("reconciling_principal") != reconciling_principal:
            raise _refuse("approval does not bind the reconciling principal")
        if not str(body.get("policy_version", "")).strip():
            raise _refuse("approval does not bind its policy version")
        approver = self._authenticate_admin_token(approver_token)
        if approver.principal != str(body.get("approver_principal", "")):
            raise _refuse("approval token principal is not the documented approver")
        if approver.principal == reconciling_principal:
            raise _refuse(
                "approval must be authenticated by a principal other than the reconciler"
            )
        return approver

    def _authenticate_admin_token(self, approver_token: str | None) -> Identity:
        """The one detached-token path both approvals share: audience
        ``gateway-admin``, scope ``stg:admin``, unexpired at the seam clock.
        A missing token is ``forbidden`` (a document alone is not approval);
        malformed or expired tokens are ``unauthenticated``; a wrong
        audience or scope is ``forbidden``."""
        if self._issuer_secret is None:
            raise errors.OperationFailure(
                errors.failure("not_ready", "no approval issuer is configured")
            )
        if approver_token is None:
            raise errors.OperationFailure(
                errors.failure("forbidden", "approval token rejected: missing_token")
            )
        try:
            return validate(
                self._issuer_secret,
                approver_token,
                audience="gateway-admin",
                required_scopes=("stg:admin",),
                now=self._now_epoch(),
            )
        except IdentityRejected as rejected:
            code = (
                "forbidden"
                if rejected.reason in {"wrong_audience", "insufficient_scope"}
                else "unauthenticated"
            )
            raise errors.OperationFailure(
                errors.failure(code, f"approval token rejected: {rejected.reason}")
            ) from None

    def verify_approval(
        self,
        approval_ref: dict[str, Any],
        *,
        change_id: str,
        expected_generation: int,
        approver_token: str | None = None,
    ) -> Identity:
        """Independent approval authentication (PRD-12; design Decision 7).

        An approval is two things that must agree: a stored, sha-pinned
        document binding {change_id, expected_generation, approver_principal,
        policy_version}, and a detached HMAC token issued to the named
        approver (audience ``gateway-admin``, scope ``stg:admin``). The
        applier's own admin identity authorizes nothing here — a stored
        document without its token, a token without its document, a token
        for anyone other than the documented approver, or a binding for any
        other change+generation all fail closed. Rejections map per WP02:
        a missing token is ``forbidden`` (a document alone is not approval,
        contract §3); malformed/bad-signature/expired tokens are
        ``unauthenticated``; wrong audience or scope is ``forbidden``.
        """
        if self._issuer_secret is None:
            raise errors.OperationFailure(
                errors.failure("not_ready", "no approval issuer is configured")
            )
        sha = str(approval_ref.get("sha256", ""))
        doc = self._content.get_document(sha)
        if doc is None:
            raise errors.OperationFailure(
                errors.failure("not_found", "approval document not stored")
            )
        if hashlib.sha256(doc["raw_bytes"]).hexdigest() != sha:
            raise errors.OperationFailure(
                errors.failure("forbidden", "approval document bytes do not match its digest")
            )
        body = doc["content"]
        if (
            body.get("change_id") != change_id
            or body.get("expected_generation") != expected_generation
        ):
            raise errors.OperationFailure(
                errors.failure("forbidden", "approval does not bind this change+generation")
            )
        if not str(body.get("policy_version", "")).strip():
            # Final-fold row 3 (issue #450): the binding set this method
            # documents is four keys, and the origin derivation's quartet
            # matches it — a minted-token approval missing policy_version
            # was accepted while the derivation refused it the gateway
            # kind (accepted-but-unmarked). The validation and the
            # derivation now agree on all four.
            raise errors.OperationFailure(
                errors.failure("forbidden", "approval does not bind its policy version")
            )
        if approver_token is None:
            raise errors.OperationFailure(
                errors.failure("forbidden", "approval token rejected: missing_token")
            )
        approver = self._authenticate_admin_token(approver_token)
        if approver.principal != str(body.get("approver_principal", "")):
            raise errors.OperationFailure(
                errors.failure(
                    "forbidden", "approval token principal is not the documented approver"
                )
            )
        return approver

    def _dispatch_change(
        self,
        change: dict[str, Any],
        request_id: str,
        now: str,
        approver_principal: str,
    ) -> None:
        """Run the kind's checks, then commit exactly once: bump the
        canonical generation, refresh the bench-row projection (Task-5
        mandate — observe must never lag the authority), mark the change
        applied, and emit the kind's event (Task 6).

        ``approver_principal`` is the independently authenticated approver
        change_apply verified (never the applier); the registry kinds
        record it in the package lock's approval block (WP08 Task 7)."""
        kind = str(change["kind"])
        bench_id = str(change["bench_id"])
        handler: Callable[[dict[str, Any], str, str], str] = {
            "package_admission": self._apply_package_admission,
            "configuration_activation": self._apply_configuration_activation,
            "trip_reset": self._apply_trip_reset,
        }[kind]
        event_kind = handler(change, bench_id, approver_principal)
        # The bump is a compare-and-swap on the fence change_apply already
        # verified (the G4 foldref CAS): a second apply that also passed the
        # upfront fence while the change was still ``proposed`` finds the
        # bench moved here and refuses — one bump per apply, ever, even with
        # two ungated writers interleaving. The refusal is the same conflict
        # the upfront fences serve, and the loser's outcome recorder then
        # cannot touch the winner's record (its write is state-conditional).
        new_generation = self._store.bump_generation(
            bench_id, now, expected_generation=int(change["expected_generation"])
        )
        if new_generation is None:
            current = self._store.current_generation(bench_id)
            raise errors.OperationFailure(
                errors.failure(
                    "conflict",
                    f"bench {bench_id} is at generation {current},"
                    f" not {change['expected_generation']}",
                )
            )
        row = self._store.get_bench(bench_id)
        if row is not None:
            self._store.put_bench(
                bench_id,
                new_generation,
                row["qualification"],
                row["configuration_json"],
                row["licence"],
                now,
            )
        self._store.set_change_state(str(change["change_id"]), "applied", [], now)
        # D4 (interface-errata slice): the event pins the change's target
        # package ref — the immutable document the admission/activation
        # acted on. The change id, kind, request id and generation are
        # change_get's to serve (§9); the closed event def has no channel.
        self._emit(
            event_kind,
            bench_id,
            None,
            evidence=json.loads(str(change["target_ref_json"])),
        )

    def _apply_trip_reset(
        self, change: dict[str, Any], bench_id: str, _approver_principal: str
    ) -> str:
        """Trip reset requires no live trip condition on the bench projection
        (contract: reset cannot re-arm or restart a test — reconciled
        physical state); a tripped bench is ``policy_denied``."""
        bench = self._store.get_bench(bench_id)
        if bench is None:
            raise errors.OperationFailure(errors.failure("not_found", f"bench {bench_id}"))
        if self._bench_projection(bench)["tripped"]:
            raise errors.OperationFailure(
                errors.failure("policy_denied", f"bench {bench_id} is tripped; reset is refused")
            )
        return "bench_changed"

    def _apply_configuration_activation(
        self, change: dict[str, Any], bench_id: str, approver_principal: str
    ) -> str:
        """Idle boundary first: a live bench lease refuses activation —
        registry.activation.activate's ``not_idle``, surfaced as
        ``not_ready``.

        WP08 Task 7: with a registry session wired, the kind admits the
        target closure (the same surface package_admission dispatches
        through) and activates it — ``activate(admitted, *,
        bench_generation, bench_has_live_lease, records_dir, activated_at)``
        writes the per-bench activation record binding the admitted lock
        digest into the generation this change creates. The
        ``bench_has_live_lease=False`` argument is justified by the idle
        refusal above, never assumed.
        Without a session the kind still records ``failed``/``not_ready``
        rather than fabricating an activation record (the WP07 posture,
        pinned by test_seam_admin and test_registry_changes)."""
        if self._live_lease(bench_id) is not None:
            raise errors.OperationFailure(
                errors.failure("not_ready", f"bench {bench_id} holds a live lease; not idle")
            )
        session = self._require_registry_session()
        admitted = self._admit_registry_target(change, approver_principal)
        try:
            activate(
                admitted,
                bench_generation=int(change["expected_generation"]),
                bench_has_live_lease=False,  # the idle refusal above owns this
                records_dir=session.records_dir / bench_id,
                activated_at=self._now_iso(),
            )
        except ActivationRejected as rejected:
            code = {"not_idle": "not_ready", "generation_conflict": "conflict"}.get(
                rejected.reason, "policy_denied"
            )
            raise errors.OperationFailure(
                errors.failure(
                    code,
                    f"registry activation refused: {rejected.reason}",
                    current_revision=(
                        self._store.current_generation(bench_id)
                        if rejected.reason == "generation_conflict"
                        else None
                    ),
                )
            ) from None
        return "registry_status_changed"

    def _apply_package_admission(
        self, change: dict[str, Any], bench_id: str, approver_principal: str
    ) -> str:
        """package_admission: registry admission of the target package.

        WP08 Task 7: with a registry session wired, the kind resolves the
        target's dependency closure, checks the change's digest pin against
        the served root release, and admits — the same
        ``registry.admission.admit`` surface the WP06 suite proves (verified
        extraction into the content-addressed cache, the package lock, the
        persisted high-water view). Without a session the kind still records
        ``failed``/``not_ready`` instead of admitting anything.
        """
        self._admit_registry_target(change, approver_principal)
        return "registry_status_changed"

    def _require_registry_session(self) -> RegistrySession:
        """The wired fixture resolver session, or the honest not_ready."""
        if self._registry_session is None:
            raise errors.OperationFailure(
                errors.failure("not_ready", "registry admission is not configured")
            )
        return self._registry_session

    def _admit_registry_target(self, change: dict[str, Any], approver_principal: str) -> Admitted:
        """Resolve, digest-check, and admit the change's target closure.

        The target ref's ``sha256`` pins the root release's manifest digest:
        a pin the served registry does not match is a ``conflict`` refused
        BEFORE anything is admitted. Registry-layer refusals are decided
        failures, never undecided crashes — resolve/admit rejections map to
        ``not_found`` when the registry does not carry the target and
        ``policy_denied`` for every other gate (revocation, expiry,
        rollback, budgets, authenticity), so the change records ``failed``
        with the refusing reason instead of ``unknown``.
        """
        session = self._require_registry_session()
        target = json.loads(str(change["target_ref_json"]))
        package_id = str(target["id"])
        version = str(target["version"])
        pinned_sha = str(target["sha256"])
        try:
            closure = session.resolver.resolve(
                session.registry_id,
                package_id,
                version,
                now_ns=session.now_ns(),
                high_water=session.high_water,
            )
            root = next(
                (
                    release
                    for release in closure.releases
                    if release.package_id == package_id and release.version == version
                ),
                None,
            )
            if root is None or root.manifest_sha256 != pinned_sha:
                raise errors.OperationFailure(
                    errors.failure(
                        "conflict",
                        f"registry {session.registry_id} serves {package_id}"
                        f" {version} at a different manifest digest than pinned",
                    )
                )
            return admit(
                closure,
                cache_root=session.cache_root,
                lock_path=session.lock_path,
                limits=session.limits,
                approval=Approval(
                    principal_id=approver_principal,
                    approved_at=self._now_iso(),
                    # The approval vehicle is the two-phase change approval
                    # whose independent approver is named above; the lock
                    # schema requires a non-empty policy identity and the
                    # gateway has no richer policy registry to cite.
                    policy_id="stg:admin-change",
                    policy_version="1",
                ),
                now_ns=session.now_ns(),
                roots=session.roots,
                high_water=session.high_water,
            )
        except (
            RegistryRejected,
            AdmissionRejected,
            AuthenticityRejected,
        ) as rejected:
            code = (
                "not_found" if rejected.reason in _REGISTRY_NOT_FOUND_REASONS else "policy_denied"
            )
            raise errors.OperationFailure(
                errors.failure(code, f"registry refused: {rejected.reason}")
            ) from None

    def _record_change_outcome(self, change_id: str, state: str, reason: str, now: str) -> None:
        """Record a failed/unknown outcome — only over a change still
        ``proposed``. Every terminal record is load-bearing evidence and
        is never rewritten: a post-commit crash leaves the applied record
        truthful, and a re-apply attempt on a failed/unknown change must
        neither reclassify it (A06 — the undecided record IS the crash
        evidence) nor rewrite its audit reasons (``reasons[0]`` is what
        the inhibited-state alert renders verbatim). The guarantee is the
        write itself, not this read: the outcome write is state-conditional
        (``WHERE change_id=? AND state='proposed'``), so a record that
        left ``proposed`` between the read and the write is unwritable no
        matter how two concurrent appliers interleave — the read is only
        the skip-the-useless-write fast path (the G4 foldref CAS)."""
        change = self._store.get_change(change_id)
        if change is not None and change["state"] == "proposed":
            self._store.set_change_state(change_id, state, [reason], now, only_if_state="proposed")

    def _change_projection(self, change_id: str) -> dict[str, Any]:
        """Contract change object; ``get_change`` returns the target ref as
        stored JSON text and the reasons as a parsed list (Task 2 pins).
        A terminal change that has been reconciled carries the optional
        ``reconciliation`` object; a record with no reconciliation row
        carries no field (the corpus admits it only on failed/unknown)."""
        change = self._store.get_change(change_id)
        if change is None:
            raise errors.OperationFailure(errors.failure("not_found", f"change {change_id}"))
        projection = {
            "change_id": change["change_id"],
            "bench_id": change["bench_id"],
            "kind": change["kind"],
            "target_ref": json.loads(str(change["target_ref_json"])),
            "expected_generation": int(change["expected_generation"]),
            "reason": change["reason"],
            "state": change["state"],
            "reasons": change["reasons"],
            "created_at": change["created_at"],
            "updated_at": change["updated_at"],
        }
        reconciliation = self._store.get_change_reconciliation(change_id)
        if reconciliation is not None:
            projection["reconciliation"] = {
                "reason": reconciliation["reason"],
                "evidence_ref": json.loads(str(reconciliation["evidence_ref_json"])),
                "reconciled_by": reconciliation["reconciled_by"],
                "approver_principal": reconciliation["approver_principal"],
                "reconciled_at": reconciliation["reconciled_at"],
            }
        return projection

    # --- projections and helpers ---------------------------------------------

    def _bench_projection(self, row: dict[str, Any]) -> dict[str, Any]:
        """Contract bench object; the stored configuration text is the ref source.

        Task 2 rows are storage-shaped (``configuration_json`` etc.) and the
        vendored bench $def is closed (``additionalProperties: false``, no
        licence field), so the seam owns the contract projection.
        """
        return {
            "bench_id": row["bench_id"],
            "generation": row["generation"],
            "qualification": row["qualification"],
            "tripped": False,
            "busy": self._live_lease(row["bench_id"]) is not None,
            "configuration": _bench_configuration_ref(row),
        }

    def _device_projection(self, row: dict[str, Any]) -> dict[str, Any]:
        """Contract device object; descriptor ref from the stored raw text."""
        descriptor_text = row["descriptor_json"]
        descriptor = json.loads(descriptor_text)
        # Full-form descriptors carry descriptor_version (there is no
        # ``version`` key); rows admitted before the conversion still carry
        # ``version``. The "1" tail is the pre-dialect fallback for rows
        # predating both — never fabricated for a full-form row.
        version = descriptor.get("version") or descriptor.get("descriptor_version")
        # VR-16's API-view surface (issue #217), carried to the wire with
        # interface 0.1.1 (issue #450 F4 — the CON-10 amendment's promised
        # field): the conformance object is the Q6 classification of the
        # stored pin, present iff the descriptor pins an otdp_version.
        # The acknowledged-pin map comes from the ROW (issue #219, D11):
        # the admission record's persisted acknowledgement — pure over the
        # row, and a corrupt record reads as unacknowledged (the
        # conservative warning direction).
        acknowledged: dict[str, str] | None = None
        record_text = row.get("acknowledgement_json")
        if record_text:
            try:
                record = json.loads(record_text)
                acknowledged = {str(row["device_id"]): str(record["otdp_version"])}
            except (KeyError, TypeError, ValueError):
                acknowledged = None
        conformance = _device_conformance(
            row.get("device_id"), descriptor, acknowledged_pins=acknowledged
        )
        device: dict[str, Any] = {
            "device_id": row["device_id"],
            "generation": row["generation"],
            "profiles": json.loads(row["profiles_json"]),
            "descriptor": {
                "id": str(descriptor.get("id", row["device_id"])),
                "version": str(version if version is not None else "1"),
                "sha256": hashlib.sha256(descriptor_text.encode()).hexdigest(),
            },
            "identity_state": row["identity_state"],
            # D2 leg 1 (interface 0.1.1): the constant content-origin twin.
            # Every device row IS an admitted descriptor, so the derivation
            # is a constant — and the document sub-object is OMITTED here
            # (the adjacent descriptor field already carries the triple).
            "origin": {"kind": "plugin", "basis": "admitted-device-ref"},
        }
        if conformance is not None:
            device["conformance"] = conformance
        return device

    def _cursor_offset(self, principal: str, cursor: str | None, stream: str) -> int:
        if cursor is None:
            return 0
        decoded = decode_cursor(cursor, principal)
        if decoded is None or decoded[0] != stream:
            raise errors.OperationFailure(
                errors.failure("invalid_request", "cursor is not valid for this request")
            )
        _, raw = decoded
        try:
            return int(raw)
        except ValueError:
            raise errors.OperationFailure(
                errors.failure("invalid_request", "cursor sequence is not numeric")
            ) from None

    # --- control helpers --------------------------------------------------------

    def _emit(
        self, kind: str, bench_id: str, run_id: str | None, evidence: dict[str, Any] | None = None
    ) -> None:
        """Durable bench event stream (Task 6): kind from the seven, append
        to ``bench.{bench_id}``, retention-trimmed after every emit."""
        append_bench_event(
            self._store,
            kind,
            bench_id,
            run_id,
            evidence,
            keep=self._limits["max_page_size"] * 10,
            now_iso=self._now_iso,
        )

    def _emit_evidence_gap(self, bench_id: str, run_id: str, failures: int) -> None:
        """One ``evidence_gap`` per drain when monitor retention failed —
        evidence write failures are loud, never dropped (invariant 6).
        D4 (interface-errata slice): the count left the wire for the
        gateway log; the event's presence IS the signal, pinned to the
        run's binding document."""
        _LOG.warning("evidence_gap run_id=%s retention_failures=%d", run_id, failures)
        self._emit("evidence_gap", bench_id, run_id)

    def _run_projection(self, run_id: str) -> dict[str, Any]:
        """Contract ``run`` object (interface/0.1.0 ``run`` def: closed,
        seven fields; outcome/safe_state/terminal_record are null until
        terminal, and terminal-without-a-durable-record is honest
        uncertainty — outcome_unknown/unknown, never a fabricated pass)."""
        # The worker persists the terminal record before publishing terminal
        # queue state. Read that state first: a terminal observation must then
        # see its record, while an earlier running observation can stay pending.
        state_row = self._store.get_run_state(run_id)
        run = self._store.get_run(run_id)
        if run is None:
            raise errors.OperationFailure(errors.failure("not_found", f"run {run_id}"))
        if state_row is None:
            # Seam-visible runs carry a queue-state row (run_start always
            # writes one); there is no bench_id source without it.
            raise errors.OperationFailure(
                errors.failure("not_found", f"run {run_id} has no queue state")
            )
        record = run["terminal"]
        if state_row["state"] != "terminal":
            outcome = None
            safe_state = None
            terminal_record = None
        elif record is None:
            outcome = "outcome_unknown"
            safe_state = "unknown"
            terminal_record = None
        else:
            outcome = str(record["outcome"])
            safe_state = str(record["safe_state"])
            terminal_record = {
                "id": str(record["run_id"]),
                "version": str(record["contract_version"]),
                "sha256": hashlib.sha256(
                    json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest(),
            }
        return {
            "run_id": run_id,
            "bench_id": state_row["bench_id"],
            "revision": state_row["revision"],
            "state": state_row["state"],
            "outcome": outcome,
            "safe_state": safe_state,
            "terminal_record": terminal_record,
        }

    def _lease_projection(self, lease: Lease) -> dict[str, Any]:
        """Contract lease object (interface/0.1.0 ``lease`` def: closed,
        five fields — the holder is deliberately not exposed)."""
        return {
            "lease_id": lease.lease_id,
            "bench_id": lease.bench_id,
            "sequence": lease.sequence,
            "expires_at": lease.expires_at,
            "state": lease.state,
        }

    def _live_lease(self, bench_id: str) -> Lease | None:
        """The bench's ACTIVE lease, iff its stored ``expires_at`` is still
        in the future at the seam's injected clock (D13).

        The stored stamp is the read-time oracle — ``limits.max_lease_ms``
        bounds what ``lease_create`` may mint, never what a read decides —
        and ``now >= expires_at`` means the unreleased row pins nothing:
        the bench stops reading busy and new runs/leases are admissible.
        An unparseable stamp fails the same direction (no deadline can be
        established, so the row cannot hold the bench; the takeover path
        already refuses such a row closed ``not_found``). This clears only
        the LEASE-side busy: the §5 run-side oracle stays
        ``LIVE_RUN_STATES`` over ``Store.list_run_states``.
        """
        lease = self._store.get_active_lease(bench_id)
        if lease is None:
            return None
        expiry = _parse_utc(lease.expires_at)
        now_moment = _parse_utc(self._now_iso())
        if expiry is None or now_moment is None or now_moment >= expiry:
            return None
        return lease

    def _find_lease(self, lease_id: str) -> Lease | None:
        """Locate a lease by id across benches, preferring the active row
        with the highest sequence (renewal re-issues the same lease id)."""
        found: Lease | None = None
        offset = 0
        while True:
            rows, has_more = self._store.list_benches(limit=100, offset=offset)
            for row in rows:
                for lease in self._store.list_leases(str(row["bench_id"])):
                    if lease.lease_id != lease_id:
                        continue
                    if found is None or (
                        (lease.state == "active" and found.state != "active")
                        or (lease.state == found.state and lease.sequence > found.sequence)
                    ):
                        found = lease
            if not has_more:
                return found
            offset += len(rows)

    def _assert_run_runnable(self, binding_document: Any, *, lease_present: bool = False) -> None:
        """The synchronous §5 runnability pre-check (issue #260): a run whose
        device pins sit outside the COMPOSITION's implemented-dialect row is
        refused HERE — at the POST, typed, before the request key is written
        and before any lease is consumed — instead of 202-then-``outcome_
        unknown`` under the worker's poison guard.

        Resolution is digest-addressed end to end: the binding document (the
        caller's already-fetched read) names the bench document by digest,
        the bench document names each descriptor by digest, and the bytes
        read here are the exact bytes the worker will admit (same digests —
        no TOCTOU). The inverted-guard doctrine of the surrounding pre-check
        carries over VERBATIM: an UNSTORED bench or descriptor document is
        NOT decided here — that run stays asynchronous under the worker's
        authority (the pre-check is a best-effort early refusal, never an
        admission; the worker-side floor over the full admission result is
        the authoritative layer of the same one rule).

        The bench's execution pin classifies against the composition corpus:
        the same retired/unknown/nonconforming refusals the run-path
        admission raises, surfaced at the POST with their VR-37 vocabulary
        verbatim. The floor refuses ``cross_constraint_violation:`` typed
        ``policy_denied`` — the 14-code set's declared-policy-refusal
        vehicle (the tripped-bench precedent: a declared policy fact
        refusing an operation, not contention, not capability-absence)."""
        bench_ref = binding_document["content"].get("bench")
        if not isinstance(bench_ref, dict):
            return
        bench_sha = str(bench_ref.get("sha256", ""))
        if not bench_sha:
            return
        bench_document = self._content.get_document(bench_sha)
        if bench_document is None:
            return
        try:
            bench_record = _classify_execution_pin(
                str(bench_document["content"].get("contract_version", "")),
                corpus=_corpus_root_of(self._contracts),
            )
            # Fold row 1 (issue #260): the classification is DECIDED, not
            # decorative — the routing decision's refusal fires here with
            # its VR-37 fields verbatim (retired/unknown/nonconforming
            # stored benches refuse at the POST instead of 202-then-
            # outcome_unknown).
            _refuse_execution_pin(bench_record, noun="bench document contract_version")
            pins: dict[str, Any] = {}
            approvals: list[tuple[str, str, object]] = []
            for device in bench_document["content"].get("devices", []):
                descriptor_ref = device.get("descriptor") if isinstance(device, dict) else None
                descriptor_sha = (
                    str(descriptor_ref.get("sha256", ""))
                    if isinstance(descriptor_ref, dict)
                    else ""
                )
                if not descriptor_sha:
                    return
                descriptor_document = self._content.get_document(descriptor_sha)
                if descriptor_document is None:
                    return
                descriptor = descriptor_document["content"]
                # Fold row 10: keyed by the BENCH's device id — the same
                # keying AdmittedDocuments.pins carries at the worker, so
                # the seam and worker refusals are byte-identical for one
                # lattice (Risk 4's machine check pins it).
                pins[str(device.get("id", ""))] = classify_descriptor_pin(
                    descriptor.get("otdp_version")
                )
                # The provider window leg (issue #568, CTL-12): a stored
                # provider-declaring descriptor contributes its approval's
                # expiry, resolved digest-addressed — the pinned contract
                # bytes themselves, never an unstored guess (the #260
                # inverted-guard: an UNSTORED contract is not decided here;
                # the worker's gate over the full admission result is
                # authoritative).
                transport = descriptor.get("transport")
                provider = transport.get("provider") if isinstance(transport, dict) else None
                if isinstance(provider, dict) and isinstance(provider.get("id"), str):
                    contract_document = self._content.get_document(str(provider.get("sha256", "")))
                    if contract_document is not None:
                        approval = contract_document["content"].get("approval")
                        expires = approval.get("expires_at") if isinstance(approval, dict) else None
                        approvals.append(
                            (
                                f"descriptor[{device.get('id', '')}]",
                                str(provider["id"]),
                                expires,
                            )
                        )
            _check_run_floor(pins, self._contracts)
            # The unattended-grant gate (issue #316, CTL-10): the binding
            # document's own content pins the procedure and commissioning
            # by digest — resolved here exactly as the bench document
            # above, digest-addressed end to end (the bytes read are the
            # bytes the worker will admit — no TOCTOU). The inverted-guard
            # doctrine carries over VERBATIM: an UNSTORED procedure or
            # commissioning document is NOT decided here — that run stays
            # asynchronous under the worker's authority, whose gate over
            # the full admission result is authoritative. ``lease_present``
            # is the seam's own lease_id-is-not-None (the lease itself is
            # validated by the D12 block; the helper needs presence only),
            # and the refusal rides the same handler — policy_denied, no
            # wire-schema bytes move.
            procedure_ref = binding_document["content"].get("procedure")
            procedure_sha = (
                str(procedure_ref.get("sha256", "")) if isinstance(procedure_ref, dict) else ""
            )
            commissioning_ref = binding_document["content"].get("commissioning")
            commissioning_sha = (
                str(commissioning_ref.get("sha256", ""))
                if isinstance(commissioning_ref, dict)
                else ""
            )
            procedure_document = (
                self._content.get_document(procedure_sha) if procedure_sha else None
            )
            commissioning_document = (
                self._content.get_document(commissioning_sha) if commissioning_sha else None
            )
            if procedure_document is not None and commissioning_document is not None:
                _check_unattended_grant(
                    procedure_document["content"],
                    commissioning_document["content"],
                    now_wall=self._now_iso(),
                    lease_present=lease_present,
                )
                # The provider window gate's SEAM layer (issue #568, CTL-12):
                # the same helper and vocabulary the worker calls
                # authoritatively — the wire-visible early refusal BEFORE
                # any lease is consumed, over the approvals the stored
                # documents above could answer (empty on a provider-less
                # lattice, and empty when no pinned contract was stored —
                # the inverted guard, the worker owning that lattice).
                if approvals:
                    check_provider_grant_window(
                        approvals,
                        now_wall=self._now_iso(),
                        body_ms=procedure_document["content"].get("max_body_ms"),
                        protection_ms=procedure_document["content"].get("max_protection_ms"),
                    )
        except DocumentAdmissionRejected as rejected:
            # The typed vocabulary rides inside the existing failure
            # envelope — policy_denied is already in the catalog's map; no
            # wire-schema bytes move.
            raise errors.OperationFailure(errors.failure("policy_denied", str(rejected))) from None

    def _inhibiting_change(
        self, bench_id: str, *, excluding_change_id: str | None = None
    ) -> dict[str, Any] | None:
        """The oldest unresolved change on a bench, or None.

        "Unresolved" is a terminal ``failed`` or ``unknown`` change without a
        reconciliation row: the store's per-bench enumeration is already in
        the authoritative ``(created_at, change_id)`` order the contract
        names. A reconciled record stops inhibiting without its original
        state or reasons being rewritten (the reconciliation writer itself is
        wave 3 — only the presence read lands here). ``excluding_change_id``
        lets an apply skip its own target so a terminal target answers its
        own ``conflict`` rather than inhibiting itself."""
        for change in self._store.list_changes(bench_id, states=("failed", "unknown")):
            if excluding_change_id is not None and str(change["change_id"]) == excluding_change_id:
                continue
            if self._store.get_change_reconciliation(str(change["change_id"])) is not None:
                continue
            return change
        return None

    def _affected_control(self, change: dict[str, Any]) -> tuple[bool, frozenset[tuple[str, str]]]:
        """The control one change affects, resolved from committed metadata.

        A trip reset is bench-wide (it clears the bench trip, which gates all
        control). A package admission or configuration activation is scoped
        to the immutable target it names. A target whose reference is not a
        well-formed object reference is OPAQUE: disjointness cannot be proven
        from it, so the caller must fall back to bench-wide inhibition — a
        reference the gate cannot read is never read as safety."""
        bench_id = str(change["bench_id"])
        if str(change["kind"]) == "trip_reset":
            return True, frozenset({("bench", bench_id)})
        try:
            target = json.loads(str(change["target_ref_json"]))
        except (TypeError, ValueError):
            return False, frozenset()
        if not isinstance(target, dict):
            return False, frozenset()
        target_id = target.get("id")
        if not isinstance(target_id, str) or not target_id:
            return False, frozenset()
        return True, frozenset({("bench", bench_id), ("target", target_id)})

    def _requested_control(
        self,
        operation: str,
        bench_id: str,
        *,
        binding_ref: dict[str, Any] | None = None,
    ) -> tuple[bool, frozenset[tuple[str, str]]]:
        """The control an incoming start or apply requests, from committed metadata.

        An apply's control is its bench. A start's control is the bench plus
        the objects its binding references, read from the binding document
        resolved through the content store. A binding the store does not hold
        is OPAQUE: the poison guard may still decide the run later, but the
        inhibition gate never reads an unresolvable reference as safety."""
        if operation == "change_apply":
            return True, frozenset({("bench", bench_id)})
        document = None
        if binding_ref is not None:
            document = self._content.get_document(str(binding_ref.get("sha256", "")))
        if document is None:
            return False, frozenset()
        tokens: set[tuple[str, str]] = {("bench", bench_id)}
        content = document.get("content")
        if isinstance(content, dict):
            for key in ("procedure", "bench", "policy", "package_lock", "commissioning"):
                ref = content.get(key)
                if isinstance(ref, dict):
                    ref_id = ref.get("id")
                    if isinstance(ref_id, str) and ref_id:
                        tokens.add(("target", ref_id))
        return True, frozenset(tokens)

    def _assert_change_control_available(
        self,
        bench_id: str,
        *,
        excluding_change_id: str | None = None,
        requested: tuple[bool, frozenset[tuple[str, str]]] | None = None,
    ) -> None:
        """Refuse control on a bench inhibited by an unreconciled change.

        The gate runs before a lease is used and before an apply changes the
        bench, and it reuses ``policy_denied`` with the stable
        ``change_inhibited:`` prefix, naming the oldest unresolved change.
        The outcome order is the contract's: an affected control that cannot
        be resolved falls back to bench-wide inhibition; a requested control
        the gate cannot resolve is opaque and proves nothing; a proven
        overlap inhibits that control; only proven disjointness lets control
        through. A refusal records nothing, so an inhibited sibling apply
        stays ``proposed``."""
        blocker = self._inhibiting_change(bench_id, excluding_change_id=excluding_change_id)
        if blocker is None:
            return
        change_known, change_tokens = self._affected_control(blocker)
        request_known, request_tokens = requested if requested is not None else (False, frozenset())

        def _refuse() -> errors.OperationFailure:
            return errors.OperationFailure(
                errors.failure(
                    "policy_denied",
                    f"change_inhibited: bench {bench_id} is inhibited by unreconciled"
                    f" change {blocker['change_id']} in state {blocker['state']}",
                )
            )

        if not change_known:
            raise _refuse()
        if not request_known:
            raise _refuse()
        if change_tokens & request_tokens:
            raise _refuse()
        # Both controls resolved and provably disjoint: control proceeds.

    def _assert_bench_acceptable(
        self,
        bench_id: str,
        binding_ref: dict[str, Any],
        request_id: str,
        identity: Identity,
        lease_id: str | None,
    ) -> None:
        """§5 accept-time pre-checks (D9) with the D12 takeover woven in:
        commissioned-lease validation, synchronous contention and binding
        identity, all raised BEFORE the request key is written (no dangling
        idempotency tombstone on a refused run — and no lease consumed for
        a start that is refused).

        Takeover (D12): a non-null ``lease_id`` asserts authority over the
        bench via the caller's pre-held manual lease. It is validated HERE
        — resolved through ``_find_lease``, ACTIVE on THIS bench, unexpired
        at the seam clock, holder §6 owner-or-admin — and then CONSUMED
        (store state → released), which is what lets the worker's
        ``reserve`` see an idle bench instead of ``bench_busy`` and what
        makes the lease single-shot: a consumed lease can never authorize
        a second takeover (a §9 replay of the same request never reaches
        this branch — the peek returns the existing run first). A
        VALIDATED lease is the sanctioned override of the caller's OWN
        manual authority; it never waives contention with another live
        run or another owner. Failure codes (the catalog's global 14-code
        set, per the controller ruling): unknown/expired/consumed lease
        ``not_found``; wrong-bench lease ``conflict``; non-holder
        ``forbidden``.

        Busy oracle: the store's run-state view — any run still in a live
        state (``LIVE_RUN_STATES``) owns the bench. There is no separate
        live-run registry, so activity is derived from run_states via the
        store's query surface (``list_run_states``, the read-only accessor
        added for this check). Catalog pin: operation-catalog.json declares
        no busy-specific failure code for run_start — its global
        error_http_status map gives contention the 409 ``conflict`` vehicle
        (``not_ready`` is also 409 but names a gateway-capability failure,
        not a busy bench).

        Binding match: the binding document's own top-level ``request_id``
        must equal the §9 request id, resolved exactly as ``run_check``
        resolves binding refs (content-store lookup by digest). An unstored
        digest is NOT decided here — that failure stays asynchronous (the
        worker's poison guard owns it) — so only a resolvable document can
        conflict at accept time. Note the inverted guard: an unstored
        binding still CONSUMES a presented lease, because acceptance
        itself proceeds and the run needs the bench the lease was holding.
        """
        # Change-inhibition gate FIRST: before any lease is validated or used
        # and before the request key is filed, so a refused start consumes no
        # lease and files no tombstone (ADR 0395 Accepted amendment).
        requested = self._requested_control("run_start", bench_id, binding_ref=binding_ref)
        self._assert_change_control_available(bench_id, requested=requested)
        lease: Lease | None = None
        if lease_id is not None:
            lease = self._find_lease(lease_id)
            if lease is None or lease.state != "active":
                # Unknown, released, expired-away or already consumed: the
                # lease names no authority this start can ride (§6's "a
                # late renewal cannot revive an expired lease" family).
                raise errors.OperationFailure(
                    errors.failure(
                        "not_found",
                        f"lease {lease_id} is not an active lease",
                    )
                )
            if lease.bench_id != bench_id:
                raise errors.OperationFailure(
                    errors.failure(
                        "conflict",
                        f"lease {lease_id} is held on bench {lease.bench_id}, not {bench_id}",
                    )
                )
            expiry = _parse_utc(lease.expires_at)
            now_moment = _parse_utc(self._now_iso())
            if expiry is None or now_moment is None:
                # A corrupt row/stamp is not an expiry claim: fail closed
                # with a truthful message, never a fabricated deadline.
                raise errors.OperationFailure(
                    errors.failure(
                        "not_found",
                        f"lease {lease_id} expiry {lease.expires_at!r} is not"
                        f" a parseable timestamp",
                    )
                )
            if now_moment >= expiry:
                raise errors.OperationFailure(
                    errors.failure(
                        "not_found",
                        f"lease {lease_id} expired at {lease.expires_at}",
                    )
                )
            if not is_owner_or_admin(identity, lease.holder):
                raise errors.OperationFailure(
                    errors.failure(
                        "forbidden",
                        f"lease {lease_id} is held by principal {lease.holder!r}",
                    )
                )
        for row in self._store.list_run_states(bench_id):
            if row["state"] in LIVE_RUN_STATES:
                raise errors.OperationFailure(
                    errors.failure(
                        "conflict",
                        f"bench {bench_id} is busy with run {row['run_id']} (state {row['state']})",
                    )
                )
        document = self._content.get_document(str(binding_ref.get("sha256", "")))
        if document is not None:
            bound_request_id = str(document["content"].get("request_id", ""))
            if bound_request_id != request_id:
                raise errors.OperationFailure(
                    errors.failure(
                        "conflict",
                        f"binding document names request_id {bound_request_id!r},"
                        f" not {request_id!r}",
                    )
                )
            self._assert_run_runnable(document, lease_present=lease_id is not None)
        if lease is not None:
            # Consume LAST: every refusal above leaves the holder's lease
            # untouched, and consumption still precedes the request key —
            # nothing persists for a refused run, so no partially-taken-
            # over state can survive a refused start.
            try:
                self._store.consume_lease(lease.bench_id, lease.sequence, self._now_iso())
            except LeaseNotActive:
                raise errors.OperationFailure(
                    errors.failure(
                        "conflict",
                        f"lease {lease_id} was released while the start was being decided",
                    )
                ) from None
