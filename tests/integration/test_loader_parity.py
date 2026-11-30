# tests/integration/test_loader_parity.py
"""Slice 6 (issue #228) CR-43: loader parity for published packages.

The legacy cache loader (:func:`benchweave.registry.activation.load_plugin`)
executes verified bytes with no import fence — the documented dev-loop leg.
A registry-PUBLISHED package resolves only through the OTDP loader leg
(`:func:`benchweave.registry.otdp_loading.load_otdp_plugin`` — bundle import
fence + exec-time digest re-verification). The refusal is LINEAGE-KEYED, not
a blanket break: a dev-lineage manifest (``registry_id`` ``dev-``-prefixed,
the ``publish_dev.py`` → dev origin → ``load_plugin`` loop) still loads.

Acceptance F1: a published fixture package through ``load_plugin`` refuses
``legacy_leg_refuses_published``; the dev-loop control stays green.

author: Stephen Eaton
"""

from __future__ import annotations

import hashlib
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from benchweave.registry.activation import (
    ActivationRejected,
    load_plugin,
)
from benchweave.registry.admission import (
    AdmissionLimits,
    Approval,
    admit,
)
from benchweave.registry.authenticity import load_trust_root
from benchweave.registry.resolver import (
    LocalDirectorySource,
    OriginConfig,
    ResolvedClosure,
    ResolvedRelease,
    Resolver,
)

REPO = Path(__file__).resolve().parents[2]
REG = REPO / "fixtures/registry"
NOW_NS = int(datetime(2026, 9, 12, tzinfo=UTC).timestamp() * 1_000_000_000)

MAIN_ROOT = load_trust_root("origin-main", REG / "keys" / "main.pub.pem")


def _resolve() -> ResolvedClosure:
    origins: dict[str, OriginConfig] = {
        "origin-main": OriginConfig(
            registry_id="origin-main",
            root=MAIN_ROOT,
            source=LocalDirectorySource(REG / "origin-main"),
            namespaces=("benchweave",),
        )
    }
    return Resolver(origins).resolve(
        "origin-main", "benchweave/sim-psu", "1.0.0", now_ns=NOW_NS, high_water={}
    )


def _sim_psu_release(closure: ResolvedClosure) -> ResolvedRelease:
    return next(r for r in closure.releases if r.package_id == "benchweave/sim-psu")


def _admit(closure: ResolvedClosure, work: Path) -> None:
    admit(
        closure,
        cache_root=work / "cache",
        lock_path=work / "packages.lock.json",
        limits=AdmissionLimits(
            max_archive_bytes=1_000_000, max_files=100, max_unpacked_bytes=1_000_000
        ),
        approval=Approval(
            principal_id="benchweave-test",
            approved_at="2026-09-12T00:00:00Z",
            policy_id="local-policy",
            policy_version="1.0.0",
        ),
        now_ns=NOW_NS,
        roots={"origin-main": MAIN_ROOT},
    )


def test_published_package_refused_by_legacy_leg(tmp_path: Path) -> None:
    """F1's refusal half: a published fixture package refuses BEFORE execution.

    The manifest here is the signed ``origin-main`` catalogue's sim-psu
    release — a registry-published package, exactly the class the legacy leg
    must stop loading. The named refusal fires before any import.
    """
    closure = _resolve()
    _admit(closure, tmp_path)
    release = _sim_psu_release(closure)
    with pytest.raises(ActivationRejected) as exc:
        load_plugin(
            tmp_path / "cache",
            release.manifest,
            release.manifest_sha256,
            entry_relpath="plugin/plugin.py",
        )
    assert exc.value.reason == "legacy_leg_refuses_published"


def test_dev_lineage_still_loads(tmp_path: Path) -> None:
    """F1's control half: the refusal is lineage-keyed, not a blanket break.

    A dev-prefixed ``registry_id`` (the ``publish_dev.py`` loop's
    ``dev-local`` lineage) still loads through the legacy leg — same loader,
    same cache mechanics, only the lineage differs. The end-to-end dev loop
    (publish → dev origin → admit → load → dispatch) is pinned by
    ``tests/integration/test_registry_dev_publish.py``'s roundtrip, which
    must stay green beside this control.
    """
    sha = "11" * 32
    payload = (
        b"PLUGIN_MARKER = 'dev-lineage'\n"
        b"def create_plugin(now_fn, monotonic_ns_fn):\n"
        b"    return object()\n"
    )
    entry = tmp_path / "cache" / sha / "plugin.py"
    entry.parent.mkdir(parents=True)
    entry.write_bytes(payload)
    manifest = {
        "registry_id": "dev-local",
        "payload": {
            "files": [
                {
                    "path": "plugin.py",
                    "role": "implementation",
                    "bytes": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            ]
        },
    }
    load_plugin(tmp_path / "cache", manifest, sha, entry_relpath="plugin.py")
    # The loader imported the entry under its sha-suffixed module name —
    # provably the cache-loaded module, not a stray import.
    module_name = f"plugin_py_{sha}"
    assert module_name in sys.modules
    assert sys.modules[module_name].PLUGIN_MARKER == "dev-lineage"
