# tests/contract/test_trust_root_provisioning.py
"""Slice 6 (issue #228) CR-40 / CR-41: trust-root fingerprint verification
and key lifecycle at provisioning.

Before this slice, ``build_registry_session`` trusted whatever PEM sat at
``<registry_dir>/keys/main.pub.pem`` — no out-of-band check (PRD class M2:
a swapped root makes every downstream signature check
attacker-controlled). With a trust provisioning in place (an INDEPENDENTLY
PROVISIONED verifier key), the gateway refuses to trust a root until:

* the signed fingerprint list published with the index verifies against
  that verifier (a verification failure is its own named reason),
* the list's sequence is not a rollback (monotonic authenticated updates),
* the installed root's fingerprint is LISTED for the origin (missing is
  its own named reason), and
* the listed key is ACTIVE (inactive — retired or revoked — is its own).

Key lifecycle (CR-41) rides the same channel and is distinct from
per-release yank: one authenticated metadata update retires, rotates or
revokes a key, and every release that key signed stops verifying — the
release bytes are untouched.

Gateway VERIFICATION is not changed by this file's subject (CR-13 held):
``authenticity.py`` still verifies every document against ONE trust root
per origin. What the metadata decides is which single key that is.

Every key here is generated at run time and every document is signed at
run time, so nothing depends on the uncommitted fixture private keys and
nothing skips. The fingerprint a test expects is computed here with its
own ``cryptography`` call — never through the module under test.

author: Stephen Eaton
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from benchweave.interfaces.bootstrap import REGISTRY_ORIGIN, RegistrySession, build_registry_session
from benchweave.registry.authenticity import AuthenticityRejected
from benchweave.registry.trust import TRUST_METADATA_TYPE, TrustProvisioning, fingerprint_of_pem

REPO = Path(__file__).resolve().parents[2]
REG = REPO / "fixtures" / "registry"
#: The dependency-free profile release: a whole closure in one package.
PROFILE = "benchweave/dc-psu-profile"
PROFILE_VERSION = "1.0.0"
NOW_NS = int(datetime(2026, 9, 12, tzinfo=UTC).timestamp() * 1_000_000_000)

METADATA_NAME = "trust-roots.json"
SIGNATURE_NAME = "trust-roots.sig"


# --- keys, fingerprints, signatures (built here, never through the module) -----


@dataclass(frozen=True)
class _Key:
    private_pem: bytes
    public_pem: bytes
    fingerprint: str


def _key() -> _Key:
    private = Ed25519PrivateKey.generate()
    private_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    spki = private.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return _Key(private_pem, public_pem, hashlib.sha256(spki).hexdigest())


def _sign(key: _Key, raw: bytes) -> bytes:
    loaded = serialization.load_pem_private_key(key.private_pem, password=None)
    assert isinstance(loaded, Ed25519PrivateKey)
    return loaded.sign(raw)


def _canonical(document: dict[str, Any]) -> bytes:
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode() + b"\n"


# --- a registry tree with a chosen root and a chosen signer ---------------------


def _registry(root: Path, *, installed: _Key, signer: _Key | None) -> Path:
    """``keys/main.pub.pem`` is ``installed``; the profile release is signed by ``signer``.

    ``signer=None`` copies the committed signature bytes untouched (a
    release signed by a key nobody here holds).
    """
    source = REG / "origin-main" / PROFILE / PROFILE_VERSION
    target = root / "origin-main" / PROFILE / PROFILE_VERSION
    target.mkdir(parents=True)
    (root / "keys").mkdir()
    (root / "keys" / "main.pub.pem").write_bytes(installed.public_pem)
    for name in ("manifest.json", "status.json", "payload.zip"):
        shutil.copy2(source / name, target / name)
    if signer is not None:
        for stem in ("manifest", "status"):
            raw = (target / f"{stem}.json").read_bytes()
            (target / f"{stem}.sig").write_bytes(_sign(signer, raw))
    else:
        for name in ("manifest.sig", "status.sig"):
            shutil.copy2(source / name, target / name)
    return root


def _entry(key: _Key, lifecycle: str, *, subject: str = REGISTRY_ORIGIN) -> dict[str, str]:
    return {
        "subject": subject,
        "role": "origin",
        "fingerprint": key.fingerprint,
        "lifecycle": lifecycle,
    }


def _metadata(
    registry: Path,
    entries: list[dict[str, str]],
    *,
    sequence: int,
    signer: _Key,
    raw: bytes | None = None,
) -> None:
    document = (
        raw
        if raw is not None
        else _canonical(
            {"metadata_type": TRUST_METADATA_TYPE, "sequence": sequence, "keys": entries}
        )
    )
    (registry / METADATA_NAME).write_bytes(document)
    (registry / SIGNATURE_NAME).write_bytes(_sign(signer, document))


def _provisioning(
    registry: Path,
    work: Path,
    verifier: _Key,
    *,
    minimum_sequence: int = 1,
) -> TrustProvisioning:
    return TrustProvisioning(
        verifier_pem=verifier.public_pem,
        metadata_path=registry / METADATA_NAME,
        signature_path=registry / SIGNATURE_NAME,
        minimum_sequence=minimum_sequence,
        floor_path=work / "trust-metadata-floor.json",
    )


def _session(registry: Path, work: Path, provisioning: TrustProvisioning | None) -> RegistrySession:
    return build_registry_session(registry, work, now_ns=lambda: NOW_NS, trust=provisioning)


def _resolve(session: RegistrySession) -> None:
    session.resolver.resolve(
        REGISTRY_ORIGIN, PROFILE, PROFILE_VERSION, now_ns=NOW_NS, high_water={}
    )


def _refusal(registry: Path, work: Path, provisioning: TrustProvisioning) -> AuthenticityRejected:
    with pytest.raises(AuthenticityRejected) as exc:
        _session(registry, work, provisioning)
    return exc.value


# --- F4: an unchecked trust root is refused -------------------------------------


def test_fingerprint_is_the_sha256_of_the_subject_public_key_info() -> None:
    """The fingerprint is over the key's DER, not its PEM text: a re-wrapped
    PEM is the same key and must keep its fingerprint."""
    key = _key()
    assert fingerprint_of_pem(key.public_pem) == key.fingerprint
    rewrapped = serialization.load_pem_public_key(key.public_pem).public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    assert fingerprint_of_pem(rewrapped) == key.fingerprint


def test_a_listed_active_key_verifies(tmp_path: Path) -> None:
    """F4's positive arm: a listed active key is trusted and verifies successfully."""
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    _metadata(registry, [_entry(origin, "active")], sequence=1, signer=verifier)

    session = _session(
        registry, tmp_path / "work", _provisioning(registry, tmp_path / "work", verifier)
    )
    assert session.roots[REGISTRY_ORIGIN].verify_key_pem == origin.public_pem
    _resolve(session)  # the origin's signatures verify against the provisioned root


def test_an_unlisted_root_is_refused(tmp_path: Path) -> None:
    """F4's refusal arm: the RED baseline's swapped PEM, now refused by name.

    The registry tree is byte-identical to the positive arm's; only the
    installed root differs — a key the signed list does not name. At base
    this session built and trusted the attacker's key.
    """
    origin, attacker, verifier = _key(), _key(), _key()
    registry = _registry(tmp_path / "registry", installed=attacker, signer=origin)
    _metadata(registry, [_entry(origin, "active")], sequence=1, signer=verifier)

    refused = _refusal(
        registry, tmp_path / "work", _provisioning(registry, tmp_path / "work", verifier)
    )
    assert refused.reason == "trust_root_unlisted"


def test_an_unlisted_root_is_refused_even_when_its_own_metadata_names_it(tmp_path: Path) -> None:
    """The list is the verifier's statement, not the registry's: metadata that
    names the attacker's key but is not signed by the provisioned verifier
    does not make that key trusted."""
    attacker, impostor = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=attacker, signer=attacker)
    verifier = _key()
    # Signed by an impostor — the classic swap: replace the root AND the list.
    _metadata(registry, [_entry(attacker, "active")], sequence=1, signer=impostor)

    refused = _refusal(
        registry, tmp_path / "work", _provisioning(registry, tmp_path / "work", verifier)
    )
    assert refused.reason == "trust_metadata_signature_invalid"


@pytest.mark.parametrize("lifecycle", ["retired", "revoked"])
def test_an_inactive_key_is_refused_as_inactive_not_missing(tmp_path: Path, lifecycle: str) -> None:
    """T1: an inactive key is distinguished from a missing one."""
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    _metadata(registry, [_entry(origin, lifecycle)], sequence=2, signer=verifier)

    refused = _refusal(
        registry, tmp_path / "work", _provisioning(registry, tmp_path / "work", verifier)
    )
    assert refused.reason == "trust_root_inactive"


def test_armed_provisioning_refuses_without_the_signed_list(tmp_path: Path) -> None:
    """Once a verifier is provisioned there is no unchecked path: a registry
    with no fingerprint list refuses, it never falls back to the raw PEM."""
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    # No trust-roots.json written at all.

    refused = _refusal(
        registry, tmp_path / "work", _provisioning(registry, tmp_path / "work", verifier)
    )
    assert refused.reason == "trust_metadata_absent"


def test_a_missing_signature_is_a_verification_failure(tmp_path: Path) -> None:
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    _metadata(registry, [_entry(origin, "active")], sequence=1, signer=verifier)
    (registry / SIGNATURE_NAME).unlink()

    refused = _refusal(
        registry, tmp_path / "work", _provisioning(registry, tmp_path / "work", verifier)
    )
    assert refused.reason == "trust_metadata_signature_invalid"


@pytest.mark.parametrize(
    "label",
    [
        "not-json",
        "not-an-object",
        "wrong-type",
        "no-sequence",
        "zero-sequence",
        "unknown-lifecycle",
        "unknown-role",
        "short-fingerprint",
        "uppercase-fingerprint",
        "extra-entry-field",
        "missing-entry-field",
        "duplicate-key",
        "extra-top-level-field",
    ],
)
def test_malformed_metadata_is_refused(tmp_path: Path, label: str) -> None:
    """The list is closed and complete; anything unexpected refuses, it is
    never tolerated silently."""
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    entry = _entry(origin, "active")
    documents: dict[str, bytes] = {
        "not-json": b"not json at all",
        "not-an-object": _canonical_list([entry]),  # a JSON array, not an object
        "wrong-type": _canonical(
            {"metadata_type": "something.else", "sequence": 1, "keys": [entry]}
        ),
        "no-sequence": _canonical({"metadata_type": TRUST_METADATA_TYPE, "keys": [entry]}),
        "zero-sequence": _canonical(
            {"metadata_type": TRUST_METADATA_TYPE, "sequence": 0, "keys": [entry]}
        ),
        "unknown-lifecycle": _canonical(
            {
                "metadata_type": TRUST_METADATA_TYPE,
                "sequence": 1,
                "keys": [{**entry, "lifecycle": "suspended"}],
            }
        ),
        "unknown-role": _canonical(
            {
                "metadata_type": TRUST_METADATA_TYPE,
                "sequence": 1,
                "keys": [{**entry, "role": "admin"}],
            }
        ),
        "short-fingerprint": _canonical(
            {
                "metadata_type": TRUST_METADATA_TYPE,
                "sequence": 1,
                "keys": [{**entry, "fingerprint": "abcd"}],
            }
        ),
        "uppercase-fingerprint": _canonical(
            {
                "metadata_type": TRUST_METADATA_TYPE,
                "sequence": 1,
                "keys": [{**entry, "fingerprint": entry["fingerprint"].upper()}],
            }
        ),
        "extra-entry-field": _canonical(
            {
                "metadata_type": TRUST_METADATA_TYPE,
                "sequence": 1,
                "keys": [{**entry, "notes": "extra"}],
            }
        ),
        "missing-entry-field": _canonical(
            {
                "metadata_type": TRUST_METADATA_TYPE,
                "sequence": 1,
                "keys": [{k: v for k, v in entry.items() if k != "lifecycle"}],
            }
        ),
        "duplicate-key": _canonical(
            {"metadata_type": TRUST_METADATA_TYPE, "sequence": 1, "keys": [entry, dict(entry)]}
        ),
        "extra-top-level-field": _canonical(
            {"metadata_type": TRUST_METADATA_TYPE, "sequence": 1, "keys": [entry], "next": 2}
        ),
    }
    # Signed honestly in every arm: the signature is not what refuses here.
    _metadata(registry, [], sequence=1, signer=verifier, raw=documents[label])

    refused = _refusal(
        registry, tmp_path / "work", _provisioning(registry, tmp_path / "work", verifier)
    )
    assert refused.reason == "trust_metadata_invalid"


def _canonical_list(items: list[dict[str, str]]) -> bytes:
    return json.dumps(items, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def test_a_non_key_verifier_is_refused(tmp_path: Path) -> None:
    """The provisioned verifier must be an Ed25519 public key; anything else
    is a provisioning error, never a reason to skip verification."""
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    _metadata(registry, [_entry(origin, "active")], sequence=1, signer=verifier)
    broken = TrustProvisioning(
        verifier_pem=b"not a pem\n",
        metadata_path=registry / METADATA_NAME,
        signature_path=registry / SIGNATURE_NAME,
        minimum_sequence=1,
        floor_path=tmp_path / "work" / "trust-metadata-floor.json",
    )

    refused = _refusal(registry, tmp_path / "work", broken)
    assert refused.reason == "trust_verifier_invalid"


def test_without_a_provisioning_the_local_trust_root_workflow_is_unchanged(
    tmp_path: Path,
) -> None:
    """The control: with no verifier provisioned the session builds as before.

    This is the pre-cutover and development posture — the documented local
    trust-root workflow (keep local roots disposable). It is unchanged so
    the cutover can be staged: publish the list, provision the verifier,
    and only then is the policy in effect.
    """
    origin = _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)

    session = _session(registry, tmp_path / "work", None)
    assert session.roots[REGISTRY_ORIGIN].verify_key_pem == origin.public_pem
    _resolve(session)
    assert not (tmp_path / "work" / "trust-metadata-floor.json").exists()


# --- F5: key lifecycle through one authenticated channel -------------------------


def test_rotation_retires_the_old_key_at_cutover(tmp_path: Path) -> None:
    """F5: after a recorded rotation, a retired-key-only release fails verification.

    Sequence 1 trusts key A. Sequence 2 is the rotation, in one
    authenticated update: A retired, B active. Then (1) a gateway that
    still has A installed refuses it as inactive, (2) B installs and
    verifies, and (3) the release signed only by A fails against B's root
    (the next test states that one with a single straight tree).
    """
    key_a, key_b, verifier = _key(), _key(), _key()
    tree_a = _registry(tmp_path / "tree-a", installed=key_a, signer=key_a)
    tree_b = _registry(tmp_path / "tree-b", installed=key_b, signer=key_b)

    # Before the rotation: A is active and A's release verifies.
    _metadata(tree_a, [_entry(key_a, "active")], sequence=1, signer=verifier)
    work_a = tmp_path / "work-a"
    _resolve(_session(tree_a, work_a, _provisioning(tree_a, work_a, verifier)))

    # The rotation, in one authenticated update.
    rotated = [_entry(key_a, "retired"), _entry(key_b, "active")]
    _metadata(tree_a, rotated, sequence=2, signer=verifier)
    _metadata(tree_b, rotated, sequence=2, signer=verifier)

    # (1) A still installed is refused as inactive — on a fresh work root
    # too, so this is the lifecycle ruling and not the sequence floor.
    refused = _refusal(
        tree_a,
        tmp_path / "work-a-fresh",
        _provisioning(tree_a, tmp_path / "work-a-fresh", verifier),
    )
    assert refused.reason == "trust_root_inactive"

    # (2) Under the active key, B's own release verifies.
    work_b = tmp_path / "work-b"
    session_b = _session(tree_b, work_b, _provisioning(tree_b, work_b, verifier))
    assert session_b.roots[REGISTRY_ORIGIN].verify_key_pem == key_b.public_pem
    _resolve(session_b)


def test_a_retired_key_release_fails_verification_against_the_rotated_root(
    tmp_path: Path,
) -> None:
    """The clean statement of F5's first half, with the trees kept straight.

    One registry tree serves the release signed ONLY by retired key A. The
    root provisioned from the rotated metadata is active key B. Resolving
    A's release against B's root is a signature failure.
    """
    key_a, key_b, verifier = _key(), _key(), _key()
    # The tree holds A's release bytes and signatures; the INSTALLED root is B.
    registry = _registry(tmp_path / "registry", installed=key_b, signer=key_a)
    _metadata(
        registry,
        [_entry(key_a, "retired"), _entry(key_b, "active")],
        sequence=2,
        signer=verifier,
    )
    work = tmp_path / "work"
    session = _session(registry, work, _provisioning(registry, work, verifier))
    assert session.roots[REGISTRY_ORIGIN].verify_key_pem == key_b.public_pem

    with pytest.raises(AuthenticityRejected) as exc:
        _resolve(session)
    assert exc.value.reason == "bad_signature"


def test_revocation_takes_effect_through_one_record(tmp_path: Path) -> None:
    """F5's second half: one authenticated record revokes a key across its releases.

    Sequence 3 revokes B and activates C. No release is republished, yanked
    or touched: the same bytes that verified at sequence 2 now fail, and a
    gateway that still has B installed at its keys path refuses to trust it.
    """
    key_b, key_c, verifier = _key(), _key(), _key()
    tree_b = _registry(tmp_path / "tree-b", installed=key_b, signer=key_b)
    tree_c = _registry(tmp_path / "tree-c", installed=key_c, signer=key_c)

    active_b = [_entry(key_b, "active")]
    for tree in (tree_b, tree_c):
        _metadata(tree, active_b, sequence=2, signer=verifier)
    _resolve(_session(tree_b, tmp_path / "wb", _provisioning(tree_b, tmp_path / "wb", verifier)))

    # ONE record: B revoked, C active. The release trees are not touched.
    revoked = [_entry(key_b, "revoked"), _entry(key_c, "active")]
    for tree in (tree_b, tree_c):
        _metadata(tree, revoked, sequence=3, signer=verifier)

    refused = _refusal(tree_b, tmp_path / "wb2", _provisioning(tree_b, tmp_path / "wb2", verifier))
    assert refused.reason == "trust_root_inactive"
    work_c = tmp_path / "wc"
    session_c = _session(tree_c, work_c, _provisioning(tree_c, work_c, verifier))
    _resolve(session_c)  # C-signed releases verify; B's cannot be trusted anywhere


def test_metadata_rollback_is_refused_across_a_restart(tmp_path: Path) -> None:
    """T1: monotonic authenticated updates. A replayed older list cannot
    re-activate a key this gateway has already seen retired."""
    key_a, key_b, verifier = _key(), _key(), _key()
    registry = _registry(tmp_path / "registry", installed=key_b, signer=key_b)
    work = tmp_path / "work"

    _metadata(
        registry, [_entry(key_a, "retired"), _entry(key_b, "active")], sequence=2, signer=verifier
    )
    _resolve(_session(registry, work, _provisioning(registry, work, verifier)))

    # The mirror is rolled back to sequence 1 — honestly signed — naming A
    # active again. A restart must not re-trust it.
    _metadata(registry, [_entry(key_a, "active")], sequence=1, signer=verifier)
    with pytest.raises(AuthenticityRejected) as exc:
        _session(registry, work, _provisioning(registry, work, verifier))
    assert exc.value.reason == "trust_metadata_stale_sequence"


def test_the_same_sequence_reprovisions_cleanly(tmp_path: Path) -> None:
    """Restarting on unchanged metadata is not a rollback."""
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    _metadata(registry, [_entry(origin, "active")], sequence=4, signer=verifier)
    work = tmp_path / "work"
    _session(registry, work, _provisioning(registry, work, verifier))
    _session(registry, work, _provisioning(registry, work, verifier))


def test_the_recorded_cutover_floor_is_enforced(tmp_path: Path) -> None:
    """T2: the recorded cutover. Metadata older than the provisioned floor
    refuses even on a gateway that never saw the newer sequence."""
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    _metadata(registry, [_entry(origin, "active")], sequence=2, signer=verifier)

    refused = _refusal(
        registry,
        tmp_path / "work",
        _provisioning(registry, tmp_path / "work", verifier, minimum_sequence=3),
    )
    assert refused.reason == "trust_metadata_stale_sequence"


def test_two_active_keys_for_one_origin_are_refused(tmp_path: Path) -> None:
    """The gateway verifies against ONE root per origin (CR-13: verification
    is unchanged). A list that names two active keys for one origin does
    not say which one that is, so provisioning refuses to guess."""
    key_a, key_b, verifier = _key(), _key(), _key()
    registry = _registry(tmp_path / "registry", installed=key_a, signer=key_a)
    _metadata(
        registry,
        [_entry(key_a, "active"), _entry(key_b, "active")],
        sequence=1,
        signer=verifier,
    )

    refused = _refusal(
        registry, tmp_path / "work", _provisioning(registry, tmp_path / "work", verifier)
    )
    assert refused.reason == "trust_root_ambiguous"


def test_a_malformed_floor_file_refuses_rather_than_resetting(tmp_path: Path) -> None:
    """Gateway-local state is never provenance, but a floor that cannot be
    read is not silently zero: it refuses, like a malformed high-water."""
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    _metadata(registry, [_entry(origin, "active")], sequence=1, signer=verifier)
    work = tmp_path / "work"
    work.mkdir()
    (work / "trust-metadata-floor.json").write_text("{not json", encoding="utf-8")

    refused = _refusal(registry, work, _provisioning(registry, work, verifier))
    assert refused.reason == "trust_floor_invalid"


def test_the_floor_records_the_highest_sequence_seen(tmp_path: Path) -> None:
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    work = tmp_path / "work"
    for sequence in (1, 5, 5):
        _metadata(registry, [_entry(origin, "active")], sequence=sequence, signer=verifier)
        _session(registry, work, _provisioning(registry, work, verifier))
    floor = json.loads((work / "trust-metadata-floor.json").read_bytes())
    assert floor == {"sequence": 5}


def test_an_unwritable_floor_refuses_the_provisioning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A floor that cannot be PERSISTED refuses the provisioning.

    Running without the floor would silently drop replay protection at the
    next restart, so the gateway stays down and names the cause instead of
    surfacing a raw ``OSError``. The fault is injected at the write itself
    (``os.replace``): every way of making the path unwritable through the
    filesystem fails the READ first, which is the reason the next test
    pins, and a mode-bit refusal would not hold for root.
    """
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    _metadata(registry, [_entry(origin, "active")], sequence=1, signer=verifier)
    work = tmp_path / "work"

    def _no_space_left(*args: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", _no_space_left)
    refused = _refusal(registry, work, _provisioning(registry, work, verifier))
    assert refused.reason == "trust_floor_unwritable"
    # Nothing was left behind that a later read could mistake for a floor.
    assert not (work / "trust-metadata-floor.json").exists()


def test_a_floor_that_cannot_be_read_is_refused_not_reset(tmp_path: Path) -> None:
    """An unreadable floor never resets to zero: a directory where the file
    should be refuses, on every platform and as any user."""
    origin, verifier = _key(), _key()
    registry = _registry(tmp_path / "registry", installed=origin, signer=origin)
    _metadata(registry, [_entry(origin, "active")], sequence=1, signer=verifier)
    work = tmp_path / "work"
    work.mkdir()
    (work / "trust-metadata-floor.json").mkdir()  # a directory where a file must go

    refused = _refusal(registry, work, _provisioning(registry, work, verifier))
    assert refused.reason == "trust_floor_invalid"
