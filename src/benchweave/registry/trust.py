# src/benchweave/registry/trust.py
"""Trust-root provisioning: fingerprint verification and key lifecycle.

Before this module the gateway trusted whatever PEM sat at
``<registry_dir>/keys/main.pub.pem`` — no out-of-band check (PRD §5(l.1),
class M2: a swapped root makes every downstream signature check
attacker-controlled). CR-40 closes that at provisioning, and CR-41 rides
the same channel for key lifecycle.

The channel. A signed fingerprint list (``trust-roots.json`` and its
detached signature ``trust-roots.sig``) is published with the registry
index. It is verified against an INDEPENDENTLY PROVISIONED verifier — a
public key the operator provisions outside the registry tree, so a
compromised registry cannot forge the list that vouches for its own keys.
The list names each key by the SHA-256 of its SubjectPublicKeyInfo DER
(stable across PEM re-wrapping), scoped to a subject and a key role, with
a lifecycle of ``active``, ``retired`` or ``revoked``.

What provisioning requires, each with its own named reason, so a
verification failure is never confused with a missing or an inactive key:

``trust_metadata_absent``            no list is published where expected
``trust_metadata_signature_invalid`` the list does not verify against the verifier
``trust_verifier_invalid``           the provisioned verifier is not an Ed25519 public key
``trust_metadata_invalid``           the verified list has an unexpected shape
``trust_metadata_stale_sequence``    the list is older than the recorded floor (a replay)
``trust_floor_invalid``              the local sequence floor cannot be read
``trust_floor_unwritable``           the local sequence floor cannot be persisted
``trust_root_invalid``               the installed root is not an Ed25519 public key
``trust_root_unlisted``              the installed root's fingerprint is not in the list
``trust_root_ambiguous``             the list names two active keys for one origin
``trust_root_inactive``              the listed key is retired or revoked

Monotonic authenticated updates. The list carries a ``sequence``. A list
older than the floor refuses, so a replayed list cannot re-activate a key
this gateway has already seen retired. The floor is the higher of two
anchors: ``minimum_sequence`` — the RECORDED CUTOVER, provisioned by the
operator with the verifier, which no gateway-local writer can move — and
the highest sequence this gateway has provisioned, persisted under its work
root so it survives a restart (a malformed floor file refuses; it never
resets to zero). The second anchor is gateway-local state and shares the
CR-55 posture: a local writer with access to the work root can lower it.
The recorded cutover is the anchor against that; raising it is an operator
act.

Key lifecycle. One authenticated update retires, rotates or revokes a key.
No release is republished or yanked: a release signed only by a retired or
revoked key simply stops verifying, because that key is no longer the root.

What this module does NOT change. Gateway verification. ``authenticity.py``
still verifies every document against exactly one trust root per origin;
what the list decides is which single key that is — so a list naming two
active keys for one origin refuses rather than guesses. Admission
semantics are unchanged (CR-13 held, Q12): the detection gap is
compensated by publishing-process controls, never by what admission
verifies.

This is the gateway's consumer contract. The registry repository publishes
the list; its format is ratified there (design record §4, slice 6).

author: Stephen Eaton
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from benchweave.content.json_document import DocumentRejected, load_document
from benchweave.registry.authenticity import AuthenticityRejected, TrustRoot, verify_document

#: The list's type name — a closed value, so a different document never
#: parses as a trust list by accident.
TRUST_METADATA_TYPE = "benchweave.trust-roots"
#: The published file names, beside the registry index.
METADATA_FILENAME = "trust-roots.json"
SIGNATURE_FILENAME = "trust-roots.sig"
#: The local sequence floor, under the session's work root.
FLOOR_FILENAME = "trust-metadata-floor.json"

KEY_ROLES: tuple[str, ...] = ("origin", "publisher")
KEY_LIFECYCLES: tuple[str, ...] = ("active", "retired", "revoked")
#: The role the gateway's origin verification consumes. Publisher-role
#: entries ride the same list and are consumed where publisher signatures
#: are verified (the registry's records gate).
ORIGIN_ROLE = "origin"

_METADATA_MAX_BYTES = 1_000_000
_FINGERPRINT = re.compile(r"[a-f0-9]{64}")
_ENTRY_FIELDS = frozenset({"subject", "role", "fingerprint", "lifecycle"})
_VERIFIER_ORIGIN_ID = "trust-metadata-verifier"


@dataclass(frozen=True)
class TrustProvisioning:
    """What an operator provisions to arm trust-root verification.

    ``verifier_pem`` is the independently provisioned verifier's Ed25519
    public key. ``metadata_path`` and ``signature_path`` are the published
    list and its detached signature. ``minimum_sequence`` is the recorded
    cutover: a list older than it refuses. ``floor_path`` persists the
    highest sequence provisioned (``None`` keeps the floor in memory only).
    """

    verifier_pem: bytes
    metadata_path: Path
    signature_path: Path
    minimum_sequence: int = 1
    floor_path: Path | None = None

    def __post_init__(self) -> None:
        if type(self.minimum_sequence) is not int or self.minimum_sequence < 1:
            raise ValueError("minimum_sequence must be an integer >= 1")


@dataclass(frozen=True)
class KeyEntry:
    """One key in the list: a fingerprint scoped to a subject and a role."""

    subject: str
    role: str
    fingerprint: str
    lifecycle: str


@dataclass(frozen=True)
class TrustMetadata:
    """A verified fingerprint list."""

    sequence: int
    keys: tuple[KeyEntry, ...]


def _load_ed25519_public(pem: bytes, *, reason: str) -> Ed25519PublicKey:
    try:
        key = serialization.load_pem_public_key(pem)
    except (ValueError, TypeError, UnsupportedAlgorithm) as exc:
        raise AuthenticityRejected(reason) from exc
    if not isinstance(key, Ed25519PublicKey):
        raise AuthenticityRejected(reason)
    return key


def fingerprint_of_pem(pem: bytes) -> str:
    """The SHA-256 hex digest of an Ed25519 public key's SubjectPublicKeyInfo DER.

    Refuses ``trust_root_invalid`` for anything that is not an Ed25519
    public key.
    """
    key = _load_ed25519_public(pem, reason="trust_root_invalid")
    return hashlib.sha256(
        key.public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    ).hexdigest()


def load_trust_metadata(raw: bytes, signature: bytes, *, verifier_pem: bytes) -> TrustMetadata:
    """Verify a fingerprint list against the provisioned verifier and validate it.

    Nothing in the list is READ until its signature over the served bytes
    verifies. The strict loader bounds and parses the bytes first (that is
    what the tree's ``verify_document`` takes, and the resolver's own
    order); a duplicate key or a non-finite number refuses there. The
    signature is then checked over the ORIGINAL bytes, and only a verified
    document has its shape validated — which is closed: every unexpected
    field, value or duplicate refuses.
    """
    _load_ed25519_public(verifier_pem, reason="trust_verifier_invalid")
    verifier = TrustRoot(origin_id=_VERIFIER_ORIGIN_ID, verify_key_pem=verifier_pem)
    try:
        document = load_document(
            raw, hashlib.sha256(raw).hexdigest(), max_bytes=_METADATA_MAX_BYTES
        )
    except DocumentRejected as exc:
        raise AuthenticityRejected("trust_metadata_invalid") from exc
    try:
        verify_document(document, signature, verifier)
    except AuthenticityRejected as exc:
        # The verifier's validity was checked above, so what remains is the
        # signature itself: the list is not the verifier's statement.
        raise AuthenticityRejected("trust_metadata_signature_invalid") from exc
    return _validated(document.content)


def _validated(content: dict[str, object]) -> TrustMetadata:
    def invalid() -> AuthenticityRejected:
        return AuthenticityRejected("trust_metadata_invalid")

    if set(content) != {"metadata_type", "sequence", "keys"}:
        raise invalid()
    if content["metadata_type"] != TRUST_METADATA_TYPE:
        raise invalid()
    sequence = content["sequence"]
    if type(sequence) is not int or sequence < 1:
        raise invalid()
    rows = content["keys"]
    if not isinstance(rows, list):
        raise invalid()
    keys: list[KeyEntry] = []
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != _ENTRY_FIELDS:
            raise invalid()
        subject = row.get("subject")
        role = row.get("role")
        fingerprint = row.get("fingerprint")
        lifecycle = row.get("lifecycle")
        if not (
            isinstance(subject, str)
            and isinstance(role, str)
            and isinstance(fingerprint, str)
            and isinstance(lifecycle, str)
        ):
            raise invalid()
        if (
            not subject
            or role not in KEY_ROLES
            or lifecycle not in KEY_LIFECYCLES
            or _FINGERPRINT.fullmatch(fingerprint) is None
        ):
            raise invalid()
        identity = (subject, role, fingerprint)
        if identity in seen:
            raise invalid()
        seen.add(identity)
        keys.append(
            KeyEntry(subject=subject, role=role, fingerprint=fingerprint, lifecycle=lifecycle)
        )
    return TrustMetadata(sequence=sequence, keys=tuple(keys))


def _read_bytes(path: Path, *, unavailable: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise AuthenticityRejected(unavailable) from exc


def _read_floor(path: Path | None) -> int:
    """The persisted floor; ``0`` when none was ever written."""
    if path is None:
        return 0
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return 0
    except OSError as exc:
        raise AuthenticityRejected("trust_floor_invalid") from exc
    try:
        content = json.loads(raw)
    except ValueError as exc:
        raise AuthenticityRejected("trust_floor_invalid") from exc
    if not isinstance(content, dict) or set(content) != {"sequence"}:
        raise AuthenticityRejected("trust_floor_invalid")
    sequence = content["sequence"]
    if type(sequence) is not int or sequence < 0:
        raise AuthenticityRejected("trust_floor_invalid")
    return sequence


def _write_floor(path: Path | None, sequence: int) -> None:
    """Persist the floor atomically: a crash mid-write never leaves torn JSON.

    A floor that cannot be written refuses the provisioning. Running
    without the persisted floor would silently drop replay protection
    across the next restart, so the gateway stays down and says why.
    """
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        staged = path.with_name(path.name + ".tmp")
        staged.write_bytes(
            json.dumps({"sequence": sequence}, separators=(",", ":")).encode() + b"\n"
        )
        os.replace(staged, path)
    except OSError as exc:
        raise AuthenticityRejected("trust_floor_unwritable") from exc


def provision_trust_root(
    origin_id: str, pub_pem_path: Path, provisioning: TrustProvisioning
) -> TrustRoot:
    """Trust an installed origin root only after the signed list vouches for it.

    Returns the root when the verified list names the installed key's
    fingerprint for ``origin_id`` in the origin role with an ``active``
    lifecycle, and advances the local sequence floor. Refuses otherwise,
    with the reason naming which requirement failed (see the module
    docstring's list). This is provisioning posture, not admission
    semantics (CR-13 held, Q12): what admission verifies is unchanged, and
    a plugin's intent is compensated by publishing-process controls, never
    by this gate.
    """
    raw = _read_bytes(provisioning.metadata_path, unavailable="trust_metadata_absent")
    signature = _read_bytes(
        provisioning.signature_path, unavailable="trust_metadata_signature_invalid"
    )
    metadata = load_trust_metadata(raw, signature, verifier_pem=provisioning.verifier_pem)

    floor = max(provisioning.minimum_sequence, _read_floor(provisioning.floor_path))
    if metadata.sequence < floor:
        raise AuthenticityRejected("trust_metadata_stale_sequence")

    root = TrustRoot(origin_id=origin_id, verify_key_pem=pub_pem_path.read_bytes())
    fingerprint = fingerprint_of_pem(root.verify_key_pem)
    scoped = [key for key in metadata.keys if key.subject == origin_id and key.role == ORIGIN_ROLE]
    listed = [key for key in scoped if key.fingerprint == fingerprint]
    if not listed:
        raise AuthenticityRejected("trust_root_unlisted")
    if listed[0].lifecycle != "active":
        raise AuthenticityRejected("trust_root_inactive")
    if sum(1 for key in scoped if key.lifecycle == "active") != 1:
        raise AuthenticityRejected("trust_root_ambiguous")

    _write_floor(provisioning.floor_path, metadata.sequence)
    return root
