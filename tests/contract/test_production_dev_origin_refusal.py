# tests/contract/test_production_dev_origin_refusal.py
"""Slice 6 (issue #228) Q17: a production-mode gateway structurally refuses
unsigned development origins.

A ``dev-unsigned`` origin skips exactly the two authenticity checks. That
is the honest development posture, and before this slice nothing stopped
such an origin from being routed by a gateway running in production — the
only thing between them was guidance. The ruling (PRD §9 Q17): a
production-mode gateway refuses dev-unsigned origins structurally.

Development mode is preserved: it is the default posture (no
``BENCHWEAVE_ENV=production``), and the documented local workflow — the
``publish_dev.py`` loop over a disposable dev root — runs there unchanged
(pinned end to end by ``tests/contract/test_registry_unsigned.py`` and
``tests/integration/test_registry_dev_publish.py``).

The refusal is ONE structural fence, where an origin enters a production
resolver. There is no second check at resolve time on purpose: an origin
that cannot enter the map cannot be resolved, and the tree prunes
duplicated posture re-checks (``resolver.py``, ``Resolver.__init__``).

The environment wiring — ``BENCHWEAVE_ENV=production`` puts the gateway's
session resolver in production posture — is pinned with the other
entry-point wiring in ``tests/cli/test_trust_provisioning_env.py``.

author: Stephen Eaton
"""

from __future__ import annotations

from pathlib import Path

import pytest

from benchweave.registry.resolver import (
    LocalDirectorySource,
    OriginConfig,
    Resolver,
)
from benchweave.registry.schemas import RegistryRejected

REPO = Path(__file__).resolve().parents[2]
REG = REPO / "fixtures" / "registry"


def _dev_origin(root: Path) -> OriginConfig:
    """A development origin, exactly as the dev loop configures one."""
    return OriginConfig(
        registry_id="dev-local",
        root=None,
        source=LocalDirectorySource(root / "dev-local"),
        namespaces=("dev",),
        signature_policy="dev-unsigned",
    )


def _signed_origin() -> OriginConfig:
    from benchweave.registry.authenticity import load_trust_root

    return OriginConfig(
        registry_id="origin-main",
        root=load_trust_root("origin-main", REG / "keys" / "main.pub.pem"),
        source=LocalDirectorySource(REG / "origin-main"),
        namespaces=("benchweave",),
    )


@pytest.mark.parametrize("with_signed", [False, True], ids=["alone", "beside-a-signed-origin"])
def test_production_refuses_a_dev_unsigned_origin(tmp_path: Path, with_signed: bool) -> None:
    """F6's refusal: a production-mode resolver refuses to hold a dev origin.

    Beside a signed origin or alone — a dev origin never rides a production
    gateway's map, so it can never be resolved from one (the KILL direction).
    """
    origins = {"dev-local": _dev_origin(tmp_path)}
    if with_signed:
        origins["origin-main"] = _signed_origin()
    with pytest.raises(RegistryRejected) as exc:
        Resolver(origins, production=True)
    assert exc.value.reason == "dev_origin_refused_in_production"


def test_a_production_resolver_cannot_route_a_dev_origin(tmp_path: Path) -> None:
    """Signed origins only: the dev registry id is simply not routable."""
    resolver = Resolver({"origin-main": _signed_origin()}, production=True)
    assert resolver.production is True
    assert resolver.origin_source("dev-local") is None
    assert resolver.origin_source("origin-main") is not None


def test_development_mode_keeps_the_dev_origin(tmp_path: Path) -> None:
    """F6's control: development mode retains the workflow.

    The same origin map builds and routes in development mode — the
    resolver is identical except for the mode.
    """
    origins = {"dev-local": _dev_origin(tmp_path), "origin-main": _signed_origin()}
    resolver = Resolver(origins)
    assert resolver.production is False
    assert resolver.origin_source("dev-local") is not None
