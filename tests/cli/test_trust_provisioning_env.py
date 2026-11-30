# tests/cli/test_trust_provisioning_env.py
"""Slice 6 (issue #228): the registry posture's operator surface at the entry point.

``BENCHWEAVE_TRUST_VERIFIER`` arms trust-root verification (CR-40): the
origin root is trusted only after the signed fingerprint list published
with the registry verifies against the independently provisioned verifier
and names it active. ``BENCHWEAVE_TRUST_MINIMUM_SEQUENCE`` records the
cutover. Unset, the posture is the pre-cutover and development one.

``BENCHWEAVE_ENV=production`` puts the session's resolver in production
posture (Q17), where it refuses development origins — the same switch that
arms the secret posture.

What this file pins beyond the contract suites
(``tests/contract/test_trust_root_provisioning.py``,
``tests/contract/test_production_dev_origin_refusal.py``): the ENVIRONMENT
wiring — that a set-but-unusable provisioning refuses rather than silently
disarming, that a refused root refuses the boot with a handled message
before the store opens (the production secret refusal's posture), where the
sequence floor lands, and that both keys may come from the serve env file
(obligation 29).

author: Stephen Eaton
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from click.testing import CliRunner
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from benchweave.cli import cli
from benchweave.interfaces import app_entry
from benchweave.registry.trust import TRUST_METADATA_TYPE

REPO = Path(__file__).resolve().parents[2]
REG = REPO / "fixtures" / "registry"


@pytest.fixture(autouse=True)
def clean_benchweave_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Scrub every ``BENCHWEAVE_*`` process-env key for each test, and restore.

    Autouse in this module for a reason the first full-suite run supplied:
    ``load_env_file`` writes into ``os.environ`` with a BARE write, which
    ``monkeypatch`` cannot track. A test here that loads an env file and
    does not scrub afterwards leaks its keys into every later test — and
    into every child process a later test spawns. The first build did
    exactly that: ``BENCHWEAVE_TRUST_VERIFIER`` escaped, and two unrelated
    suites (the UI login command, the event-recovery child gateway) failed
    far away with ``refusing to boot`` — a focused run never showed it.
    The fixture scrubs inherited keys too, so this module neither receives
    nor causes pollution.
    """
    original = {key: value for key, value in os.environ.items() if key.startswith("BENCHWEAVE_")}
    for key in original:
        monkeypatch.delenv(key, raising=False)
    yield
    for key in [key for key in os.environ if key.startswith("BENCHWEAVE_") and key not in original]:
        del os.environ[key]
    for key, value in original.items():
        os.environ[key] = value


def _fixture_root_fingerprint() -> str:
    """The committed fixture root's fingerprint, computed here independently."""
    key = serialization.load_pem_public_key((REG / "keys" / "main.pub.pem").read_bytes())
    return hashlib.sha256(
        key.public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    ).hexdigest()


def _verifier(tmp_path: Path) -> tuple[Path, Ed25519PrivateKey]:
    """A provisioned verifier: its public key on disk, and the private key."""
    private = Ed25519PrivateKey.generate()
    path = tmp_path / "verifier.pub.pem"
    path.write_bytes(
        private.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return path, private


def _registry(tmp_path: Path, *, lifecycle: str = "active", sequence: int = 1) -> Path:
    """The committed fixture catalogue plus a signed fingerprint list."""
    registry = tmp_path / "registry"
    shutil.copytree(REG, registry)
    document = (
        json.dumps(
            {
                "metadata_type": TRUST_METADATA_TYPE,
                "sequence": sequence,
                "keys": [
                    {
                        "subject": "origin-main",
                        "role": "origin",
                        "fingerprint": _fixture_root_fingerprint(),
                        "lifecycle": lifecycle,
                    }
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )
    (registry / "trust-roots.json").write_bytes(document)
    return registry


def _publish(registry: Path, document_signer: Ed25519PrivateKey) -> None:
    (registry / "trust-roots.sig").write_bytes(
        document_signer.sign((registry / "trust-roots.json").read_bytes())
    )


def _arm(monkeypatch: pytest.MonkeyPatch, registry: Path, verifier: Path) -> None:
    monkeypatch.delenv("BENCHWEAVE_TRUST_MINIMUM_SEQUENCE", raising=False)
    monkeypatch.setenv("BENCHWEAVE_REGISTRY_DIR", str(registry))
    monkeypatch.setenv("BENCHWEAVE_TRUST_VERIFIER", str(verifier))


def test_unarmed_by_default_no_verifier_no_floor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No ``BENCHWEAVE_TRUST_VERIFIER``: the pre-cutover posture, nothing written."""
    monkeypatch.delenv("BENCHWEAVE_TRUST_VERIFIER", raising=False)
    monkeypatch.delenv("BENCHWEAVE_TRUST_MINIMUM_SEQUENCE", raising=False)
    registry = _registry(tmp_path)  # a list is published, but no verifier is provisioned
    _publish(registry, _verifier(tmp_path)[1])
    monkeypatch.setenv("BENCHWEAVE_REGISTRY_DIR", str(registry))

    session = app_entry.registry_session_from_env(tmp_path / "data")
    assert session is not None
    assert not (tmp_path / "data" / "registry" / "trust-metadata-floor.json").exists()


def test_armed_gateway_trusts_a_listed_active_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    verifier, private = _verifier(tmp_path)
    registry = _registry(tmp_path)
    _publish(registry, private)
    _arm(monkeypatch, registry, verifier)

    session = app_entry.registry_session_from_env(tmp_path / "data")
    assert session is not None
    assert (
        session.roots["origin-main"].verify_key_pem == (REG / "keys" / "main.pub.pem").read_bytes()
    )
    # The floor lives under the session's work root, inside the data dir —
    # the unit's single writable root.
    floor = tmp_path / "data" / "registry" / "trust-metadata-floor.json"
    assert json.loads(floor.read_bytes()) == {"sequence": 1}


@pytest.mark.parametrize("lifecycle", ["retired", "revoked"])
def test_armed_gateway_refuses_an_inactive_root_and_stays_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lifecycle: str
) -> None:
    verifier, private = _verifier(tmp_path)
    registry = _registry(tmp_path, lifecycle=lifecycle, sequence=3)
    _publish(registry, private)
    _arm(monkeypatch, registry, verifier)

    with pytest.raises(RuntimeError) as exc:
        app_entry.registry_session_from_env(tmp_path / "data")
    assert "refusing to boot" in str(exc.value)
    assert "trust_root_inactive" in str(exc.value)
    assert not (tmp_path / "data" / "registry" / "trust-metadata-floor.json").exists()


def test_armed_gateway_refuses_a_swapped_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The RED baseline's swap, through the operator surface: the list names
    the committed root, an attacker's PEM sits at the keys path."""
    verifier, private = _verifier(tmp_path)
    registry = _registry(tmp_path)
    _publish(registry, private)
    attacker = (
        Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    (registry / "keys" / "main.pub.pem").write_bytes(attacker)
    _arm(monkeypatch, registry, verifier)

    with pytest.raises(RuntimeError) as exc:
        app_entry.registry_session_from_env(tmp_path / "data")
    assert "trust_root_unlisted" in str(exc.value)


@pytest.mark.parametrize("value", ["", "   "])
def test_a_blank_verifier_refuses_rather_than_disarming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    registry = _registry(tmp_path)
    monkeypatch.setenv("BENCHWEAVE_REGISTRY_DIR", str(registry))
    monkeypatch.setenv("BENCHWEAVE_TRUST_VERIFIER", value)

    with pytest.raises(RuntimeError) as exc:
        app_entry.registry_session_from_env(tmp_path / "data")
    assert "BENCHWEAVE_TRUST_VERIFIER is set but empty" in str(exc.value)


def test_an_unreadable_verifier_file_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = _registry(tmp_path)
    _arm(monkeypatch, registry, tmp_path / "absent.pub.pem")

    with pytest.raises(RuntimeError) as exc:
        app_entry.registry_session_from_env(tmp_path / "data")
    assert "cannot be read" in str(exc.value)
    assert "absent.pub.pem" not in str(exc.value)  # paths are not echoed; the class is


@pytest.mark.parametrize("value", ["0", "-1", "abc", "1.5", ""])
def test_a_non_cutover_minimum_sequence_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    verifier, private = _verifier(tmp_path)
    registry = _registry(tmp_path)
    _publish(registry, private)
    _arm(monkeypatch, registry, verifier)
    monkeypatch.setenv("BENCHWEAVE_TRUST_MINIMUM_SEQUENCE", value)

    with pytest.raises(RuntimeError) as exc:
        app_entry.registry_session_from_env(tmp_path / "data")
    assert "BENCHWEAVE_TRUST_MINIMUM_SEQUENCE must be an integer" in str(exc.value)


def test_the_recorded_cutover_refuses_an_older_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    verifier, private = _verifier(tmp_path)
    registry = _registry(tmp_path, sequence=2)
    _publish(registry, private)
    _arm(monkeypatch, registry, verifier)
    monkeypatch.setenv("BENCHWEAVE_TRUST_MINIMUM_SEQUENCE", "3")

    with pytest.raises(RuntimeError) as exc:
        app_entry.registry_session_from_env(tmp_path / "data")
    assert "trust_metadata_stale_sequence" in str(exc.value)

    monkeypatch.setenv("BENCHWEAVE_TRUST_MINIMUM_SEQUENCE", "2")
    assert app_entry.registry_session_from_env(tmp_path / "data") is not None


def test_serve_surfaces_a_refused_trust_root_as_a_handled_cli_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The production secret refusal's posture: a handled message and a
    non-zero exit, never a traceback — systemd then keeps it loudly down."""
    monkeypatch.setenv("BENCHWEAVE_DB", str(tmp_path / "state.sqlite"))
    monkeypatch.setenv("BENCHWEAVE_SECRET", "a-real-operators-secret-not-publicly-known")
    monkeypatch.delenv("BENCHWEAVE_ENV", raising=False)
    registry = _registry(tmp_path)
    monkeypatch.setenv("BENCHWEAVE_REGISTRY_DIR", str(registry))
    monkeypatch.setenv("BENCHWEAVE_TRUST_VERIFIER", str(tmp_path / "absent.pub.pem"))

    result = CliRunner().invoke(cli, ["serve"])
    assert result.exit_code != 0
    assert result.exception is None or isinstance(result.exception, SystemExit), (
        f"must be a handled error, not a traceback: {result.exception!r}"
    )
    try:  # stdout + stderr, robust to click < 8.2's mixed-stream Result
        combined = result.output + result.stderr
    except ValueError:
        combined = result.output
    assert "refusing to boot" in combined
    assert "BENCHWEAVE_TRUST_VERIFIER" in combined
    assert not (tmp_path / "state.sqlite").exists(), "the refusal fires before the store opens"


def test_both_trust_keys_may_come_from_the_serve_env_file(tmp_path: Path) -> None:
    """Obligation 29: every ``BENCHWEAVE_*`` key the serve path reads is
    allowlisted for the env file."""
    from benchweave.cli.env_file import load_env_file, serve_env_file_keys

    assert "BENCHWEAVE_TRUST_VERIFIER" in serve_env_file_keys()
    assert "BENCHWEAVE_TRUST_MINIMUM_SEQUENCE" in serve_env_file_keys()
    path = tmp_path / "benchweave.env"
    path.write_text(
        "BENCHWEAVE_TRUST_VERIFIER=/etc/benchweave/trust-verifier.pub.pem\n"
        "BENCHWEAVE_TRUST_MINIMUM_SEQUENCE=4\n",
        encoding="utf-8",
    )
    path.chmod(0o600)  # the loader refuses a credential file readable by others
    assert load_env_file(path, serve_env_file_keys()) == [
        "BENCHWEAVE_TRUST_VERIFIER",
        "BENCHWEAVE_TRUST_MINIMUM_SEQUENCE",
    ]
    # The loader wrote both keys into the REAL process environment — a bare
    # write no monkeypatch tracks. This is the leak the next test pins shut.
    assert os.environ["BENCHWEAVE_TRUST_VERIFIER"] == "/etc/benchweave/trust-verifier.pub.pem"
    assert os.environ["BENCHWEAVE_TRUST_MINIMUM_SEQUENCE"] == "4"


def test_no_test_leaks_a_verifier_key_into_the_process_environment() -> None:
    """Runs straight after the env-file test above, in file order.

    Regression pin for the first build's leak: that test left
    ``BENCHWEAVE_TRUST_VERIFIER`` set, and two unrelated suites failed far
    away because a gateway booted — in a child process — with a verifier it
    could not read. With the leak restored this fails; a focused run of the
    leaking test alone can never show it.
    """
    assert "BENCHWEAVE_TRUST_VERIFIER" not in os.environ
    assert "BENCHWEAVE_TRUST_MINIMUM_SEQUENCE" not in os.environ
    # And a gateway composed now is in the default posture, not refused.
    assert app_entry._trust_provisioning_from_env(REG, Path("/unused")) is None


# --- Q17: the production posture reaches the session's resolver -------------------


def _posture_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BENCHWEAVE_REGISTRY_DIR", raising=False)
    monkeypatch.delenv("BENCHWEAVE_TRUST_VERIFIER", raising=False)
    monkeypatch.delenv("BENCHWEAVE_TRUST_MINIMUM_SEQUENCE", raising=False)


def test_production_posture_wires_a_production_resolver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gateway enters production mode through ``BENCHWEAVE_ENV`` — the
    same switch that arms the secret posture."""
    _posture_env(monkeypatch)
    monkeypatch.setenv("BENCHWEAVE_ENV", "production")
    session = app_entry.registry_session_from_env(tmp_path)
    assert session is not None
    assert session.resolver.production is True


def test_default_posture_is_development(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ``BENCHWEAVE_ENV=production`` the session is in development
    mode — the integration suites and the local workflow boot here."""
    _posture_env(monkeypatch)
    monkeypatch.delenv("BENCHWEAVE_ENV", raising=False)
    session = app_entry.registry_session_from_env(tmp_path)
    assert session is not None
    assert session.resolver.production is False


def test_a_production_gateway_cannot_hold_a_dev_origin_even_from_a_custom_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F6's KILL direction, end to end: a development-shaped registry root
    under ``BENCHWEAVE_REGISTRY_DIR`` never yields a session that can route
    a dev origin — a production gateway has no path to one.

    The entry point wires one signed origin by construction; the structural
    refusal lives where origins enter a resolver. This pins that the two
    postures compose: production armed AND trust armed together.
    """
    verifier, private = _verifier(tmp_path)
    registry = _registry(tmp_path)
    _publish(registry, private)
    _arm(monkeypatch, registry, verifier)
    monkeypatch.setenv("BENCHWEAVE_ENV", "production")

    session = app_entry.registry_session_from_env(tmp_path / "data")
    assert session is not None
    assert session.resolver.production is True
    assert session.resolver.origin_source("dev-local") is None
    assert set(session.roots) == {"origin-main"}


# --- the operator's refusal table cannot drift from the code ----------------------


def _refusal_reasons_in_code() -> set[str]:
    """Every ``trust_`` string constant in the trust module — a reason reaches
    its raise positionally or by keyword, so the scan is by value."""
    tree = ast.parse((REPO / "src" / "benchweave" / "registry" / "trust.py").read_text("utf-8"))
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("trust_")
    }


def _refusal_reasons_in_the_operator_guide() -> set[str]:
    guide = (REPO / "docs" / "operator-guide.md").read_text("utf-8")
    section = guide.split("## 12. Trust-root provisioning", 1)[1]
    assert "### What each refusal means" in section, "the refusal table moved"
    table = section.split("### What each refusal means", 1)[1].split("### ", 1)[0]
    rows = re.findall(r"^\| `(trust_[a-z_]+)` \|", table, re.M)
    assert len(rows) == len(set(rows)), "a reason is listed twice in the table"
    return set(rows)


def test_the_operator_guide_documents_every_refusal_reason_and_no_stale_one() -> None:
    """Both directions: a reason the gateway can raise without a documented
    meaning is an operator dead end; a documented reason the code cannot
    raise is a stale row that misleads."""
    in_code = _refusal_reasons_in_code()
    documented = _refusal_reasons_in_the_operator_guide()
    assert len(in_code) >= 10  # the scan found the reasons, not an empty set
    assert in_code == documented, {
        "undocumented": sorted(in_code - documented),
        "stale": sorted(documented - in_code),
    }


def test_the_operator_guide_names_both_environment_keys() -> None:
    guide = (REPO / "docs" / "operator-guide.md").read_text("utf-8")
    section = guide.split("## 12. Trust-root provisioning", 1)[1]
    for key in ("BENCHWEAVE_TRUST_VERIFIER", "BENCHWEAVE_TRUST_MINIMUM_SEQUENCE"):
        assert key in section, f"{key} is read by the gateway and undocumented"
