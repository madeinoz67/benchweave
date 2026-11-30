"""Env-driven ASGI entry: the composed gateway, production-posture aware.

``uvicorn benchweave.interfaces.app_entry:app`` (or a programmatic
``uvicorn.run(app_entry.build(), ...)`` — what ``benchweave serve`` runs)
boots exactly what ``create_app`` composes for the integration suites —
bootstrap, REST ``/v1``, the MCP mount, the run worker — reading its inputs
from the environment so a child process can run the real app against a
chosen database file:

- ``BENCHWEAVE_DB`` (required): state database path.
- ``BENCHWEAVE_PORT``: the intended port (serve/uvicorn own the actual bind).
- ``BENCHWEAVE_FIXTURES``: fixtures directory (default: the repository
  execution lattice, resolved like the app's plugin root).
- ``BENCHWEAVE_SECRET``: identity issuer secret (default: the suites' test
  secret — REFUSED under production posture, see below).
- ``BENCHWEAVE_ENV``: set ``production`` to arm the secret posture.
- ``BENCHWEAVE_REGISTRY_DIR``: fixture registry root for the resolver
  session (default: the repository ``fixtures/registry``).
- ``BENCHWEAVE_TRUST_VERIFIER``: file holding the independently provisioned
  trust-metadata verifier's public key (issue #228, CR-40). Unset, the
  origin root is loaded as it sits — the pre-cutover and development
  posture. Set, the root is trusted only after the signed fingerprint list
  published with the registry verifies against that verifier and names it
  active; every refusal is a named reason and refuses the boot.
- ``BENCHWEAVE_TRUST_MINIMUM_SEQUENCE``: the recorded cutover — the lowest
  fingerprint-list sequence this gateway accepts (default 1). A replayed
  older list refuses.

Production secret posture (WP08 Task 14, completed by the closing
audit): with ``BENCHWEAVE_ENV=production`` the composition REFUSES to
boot when the secret is unset, empty/whitespace, or ANY publicly known
secret literal committed to the repository — not just the suites'
default test secret; the full inventory is ``_KNOWN_PUBLIC_SECRETS`` —
since a known secret in a deployment mints tokens anyone with the
public source can mint. The refusal fires before the store is opened,
so a refused boot leaves no file behind. Every other posture keeps the
suites' default-secret behaviour unchanged.

Production origin posture (issue #228, Q17): the same ``BENCHWEAVE_ENV``
switch puts the registry session's resolver in production posture, where
it structurally refuses to hold an unsigned development origin. Without
it the posture is development, and the documented local workflow over a
disposable dev root runs unchanged.

Registry wiring (the Task 7 carry): ``registry_session_from_env`` builds
the fixture resolver session (:func:`bootstrap.build_registry_session`) so
the two admin change kinds are reachable in production; its work root
lives under the data directory (the DB's parent), keeping the systemd
unit's ``ReadWritePaths={{DATA_DIR}}`` the only writable root.

The module-level ``app`` is lazy (PEP 562 ``__getattr__``): importing the
module never composes anything, so importing under a hostile/absent env
cannot half-boot a gateway — ``uvicorn ...:app`` and ``build()`` both pay
the (posture-checked) composition at access time.
"""

from __future__ import annotations

import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from benchweave.content.store import ContentStore
from benchweave.interfaces.app import create_app
from benchweave.interfaces.bootstrap import RegistrySession, build_registry_session
from benchweave.registry.authenticity import AuthenticityRejected
from benchweave.registry.trust import (
    FLOOR_FILENAME,
    METADATA_FILENAME,
    SIGNATURE_FILENAME,
    TrustProvisioning,
)
from benchweave.state.store import Store

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_FIXTURES = _REPO_ROOT / "fixtures" / "execution"
_DEFAULT_REGISTRY = _REPO_ROOT / "fixtures" / "registry"
_DEFAULT_SECRET = b"wp07-task-eleven-secret"
#: The deploy example's placeholder value (keep in sync with
#: deploy/systemd/benchweave.env.example) — public in the repo, so it is
#: refused alongside the default test secret under production posture.
ENV_EXAMPLE_PLACEHOLDER_SECRET = b"__GENERATE_AND_STORE_A_REAL_RANDOM_SECRET__"
#: Secret values that are publicly known and therefore unusable in
#: production (empty/whitespace is refused separately, below). The set is
#: the repository's FULL committed literal inventory (the WP08 closing
#: audit, Forge Important 1: an operator pasting ANY public test secret
#: must not boot production) — mechanically pinned by
#: ``tests/cli/test_serve.py``
#: (``test_known_public_secrets_covers_every_repo_secret_literal``),
#: which greps the tracked tree for secret-shaped literals and fails if
#: any is missing here, so a future test literal cannot ship
#: un-deniedlisted.
_KNOWN_PUBLIC_SECRETS = frozenset(
    {
        _DEFAULT_SECRET,
        ENV_EXAMPLE_PLACEHOLDER_SECRET,
        b"wp02-test-secret-not-a-credential",  # tests/integration/test_mcp_baseline.py
        b"wp07-cursor-v1",  # interfaces/operations.py (cursor principal-binding constant)
        b"wp07-task-eight-secret",  # tests/integration/test_mcp_tools.py
        b"wp07-task-nine-secret",  # tests/integration/test_rest_routes.py
        b"wp07-task-ten-secret",  # tests/integration/test_interface_parity.py
        b"wp08-task-seven-secret",  # tests/integration/test_registry_changes.py
        b"wp08-task-nine-secret",  # tests/cli/test_commands.py
        b"wp08-task-ten-secret",  # tests/integration/test_backup_restore.py
        b"wp08-task-eleven-secret",  # tests/cli/test_live.py
        b"wp08-task-twelve-secret",  # tests/cli/test_render.py
        b"wp08-task-fourteen-live-secret",  # retired from the tree; public via git history
        b"wp09-task-four-secret",  # tests/integration/test_poc_acceptance.py
        b"issue85-startup-admission-secret",  # tests/integration/test_startup_admission_refusal.py
        b"test-issuer-secret",  # tests/unit/test_seam_admin.py
        b"g2a-ui-suite-secret",  # tests/interfaces_ui/ui_gateway_support.py (G2a)
        # tests/cli/test_629_refusal_value_echo.py — the key-shaped value the
        # #629 arms drive through serve's boot refusals
        b"a1B2c3D4e5F6g7H8_9I0jKlMnOpQrStUvWxYz012345",
    }
)
#: The env value that arms the production secret posture.
PRODUCTION_ENV_VALUE = "production"
_LIMITS: dict[str, int] = {
    "max_json_bytes": 1048576,
    "max_page_size": 1000,
    "max_chunk_bytes": 65536,
    "max_lease_ms": 21600000,
    "min_poll_ms": 100,
    "max_admission_ms": 5000,
    # The browser-session service knobs (G2a, design §2.2): service and
    # security parameters in the existing limits table (the
    # ``max_json_bytes`` class), NOT bench safety envelopes — A02's
    # commissioning rule governs bench hazards, not gateway session
    # TTLs. Defaults are hints, deployment-tunable.
    "ui_login_code_ttl_ms": 60000,
    "ui_session_ttl_ms": 28800000,  # 8 h
    "ui_max_bridges_per_session": 4,
    # The device-page reading-tile join's decode budget (#369): how many
    # retained telemetry artifacts one page render may decode, newest
    # first. A service parameter in the same class as the session knobs
    # — NOT a bench envelope (A02's commissioning rule governs bench
    # hazards, not page-composition budgets). Default a hint,
    # deployment-tunable.
    "ui_reading_scan_rows": 200,
    # The control-region poll cadence (G3a, fork F3): the fragment's
    # base refresh interval, tightened ÷6 inside a GW-44 warning and
    # ÷30 inside critical. A service knob in the ui_* class.
    "ui_panel_poll_ms": 30000,
}

#: The run-activation quota ceilings an operator may configure (issue #167,
#: design Decision 1). REQUIRED for benches whose adapter devices construct
#: bridges: an unset knob leaves the key ABSENT from the limits mapping, so
#: ``build_run`` refuses those runs loudly instead of silently defaulting
#: (R16). Benches without commissioned adapter closures are unaffected.
_QUOTA_ENV_KEYS: tuple[tuple[str, str], ...] = (
    ("max_dataset_bytes", "BENCHWEAVE_MAX_DATASET_BYTES"),
    ("max_event_batch", "BENCHWEAVE_MAX_EVENT_BATCH"),
    ("ui_panel_poll_ms", "BENCHWEAVE_UI_PANEL_POLL_MS"),
    ("ui_login_code_ttl_ms", "BENCHWEAVE_UI_LOGIN_CODE_TTL_MS"),
    ("ui_session_ttl_ms", "BENCHWEAVE_UI_SESSION_TTL_MS"),
    ("ui_max_bridges_per_session", "BENCHWEAVE_UI_MAX_BRIDGES_PER_SESSION"),
    ("ui_reading_scan_rows", "BENCHWEAVE_UI_READING_SCAN_ROWS"),
)

#: ``BENCHWEAVE_UI``: compose the browser UI or not. The default is ON
#: (maintainer decision F2, design §12: the deploy posture is loopback
#: single-operator and the UI is the PRD's deliverable; the flag exists
#: to disable). A present-but-unknown value refuses boot — a typo must
#: not silently pick a posture.
_UI_ENV_KEY = "BENCHWEAVE_UI"
_UI_TRUTHY = frozenset({"1", "true", "on", "enable", "enabled"})
_UI_FALSY = frozenset({"0", "false", "off", "disable", "disabled"})


def _ui_enabled_from_env() -> bool:
    raw = os.environ.get(_UI_ENV_KEY)
    if raw is None:
        return True
    lowered = raw.strip().lower()
    if lowered in _UI_TRUTHY:
        return True
    if lowered in _UI_FALSY:
        return False
    # The VALUE is never printed (#629). These refusals fire on a value that
    # may have come from the credential env file, and a mangled line can put a
    # secret in value position — the same "corrupt file" precondition #626
    # accepted for a secret in KEY position. The key name is enough to find the
    # setting, and the accepted words are a public constant.
    raise RuntimeError(
        f"refusing to boot: {_UI_ENV_KEY} must be one of "
        f"{sorted(_UI_TRUTHY | _UI_FALSY)} — the UI is enabled by default"
    )


#: Seconds-granular knobs: a sub-second value is a misconfiguration,
#: not a tuning choice (fold G3 — the 999-probe refuses at boot). The
#: poll cadence (FOLD-5) joins them: a sub-second panel poll hammers
#: the gateway and the seam, same class.
_MS_FLOOR_KEYS = frozenset({"ui_login_code_ttl_ms", "ui_session_ttl_ms", "ui_panel_poll_ms"})


def _limits_from_env() -> dict[str, int]:
    """``_LIMITS`` plus the quota ceilings the environment configures.

    A present-but-invalid value refuses boot loudly (``int`` raises) — a
    typo'd ceiling must never boot a gateway that then refuses every
    adapter run with a confusing message, nor default silently.
    """
    limits = dict(_LIMITS)
    for key, env in _QUOTA_ENV_KEYS:
        raw = os.environ.get(env)
        if raw is not None:
            try:
                value = int(raw)
            except ValueError:
                # Value never printed, for the reason given at
                # _ui_enabled_from_env (#629).
                raise RuntimeError(f"refusing to boot: {env} must be an integer >= 1") from None
            floor = 1000 if key in _MS_FLOOR_KEYS else 1
            if value < floor:
                raise RuntimeError(
                    f"refusing to boot: {env} must be an integer"
                    f" >= {floor}"
                    + (
                        " (a sub-second TTL is a misconfiguration, not a tuning choice)"
                        if floor == 1000
                        else ""
                    )
                )
            limits[key] = value
    return limits


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _now_epoch() -> int:
    return int(datetime.now(UTC).timestamp())


def _require_production_secret(secret: bytes) -> None:
    """Refuse unusable secrets under production posture.

    Refused: empty/whitespace values (a trailing-``=`` typo in the env file
    must not boot token-signing with no secret) and every known-public
    value — any secret literal committed to the repository (the default
    test secret, the deploy example's placeholder, and the test suites'
    literals), all readable by anyone with the public source. The check
    runs before any store is opened, so a refused boot creates nothing on
    disk. Unset ``BENCHWEAVE_SECRET`` falls back to the default and is
    refused with it.
    """
    if os.environ.get("BENCHWEAVE_ENV") != PRODUCTION_ENV_VALUE:
        return
    stripped = secret.strip()
    if stripped and stripped not in _KNOWN_PUBLIC_SECRETS:
        return
    raise RuntimeError(
        "refusing to boot: BENCHWEAVE_ENV=production with an unusable "
        "BENCHWEAVE_SECRET (empty or whitespace, or a publicly known value "
        "— any secret literal committed to the repository, e.g. the "
        "default test secret) — set a real secret (e.g. the one "
        "`benchweave setup` wrote to benchweave.env, kept mode 0600, or on "
        "Windows kept restricted to the gateway's account)"
    )


def _trust_provisioning_from_env(registry_dir: Path, work_root: Path) -> TrustProvisioning | None:
    """The trust-root provisioning from the environment (CR-40, issue #228).

    ``BENCHWEAVE_TRUST_VERIFIER`` unset is the pre-cutover and development
    posture: ``None``, and the origin root is loaded as it sits. Set, it
    names the file holding the INDEPENDENTLY PROVISIONED verifier's public
    key — provisioned by the operator outside the registry tree, so a
    compromised registry cannot forge the list that vouches for its own
    keys. A value that is set but unusable (blank, or a file that cannot be
    read) refuses: a provisioning that silently disarms is the defect this
    closes. ``BENCHWEAVE_TRUST_MINIMUM_SEQUENCE`` records the cutover — the
    floor no gateway-local writer can lower.
    """
    configured = os.environ.get("BENCHWEAVE_TRUST_VERIFIER")
    if configured is None:
        return None
    if not configured.strip():
        raise RuntimeError(
            "refusing to boot: BENCHWEAVE_TRUST_VERIFIER is set but empty or "
            "whitespace-only — unset it for the development posture, or name the "
            "file holding the provisioned trust-metadata verifier's public key"
        )
    try:
        verifier_pem = Path(configured).read_bytes()
    except OSError as error:
        raise RuntimeError(
            "refusing to boot: BENCHWEAVE_TRUST_VERIFIER names a file that cannot "
            f"be read ({type(error).__name__}) — provision the trust-metadata "
            "verifier's public key there before requiring the trust policy"
        ) from error
    minimum = os.environ.get("BENCHWEAVE_TRUST_MINIMUM_SEQUENCE")
    minimum_sequence = 1
    if minimum is not None:
        if not minimum.strip().isdigit() or int(minimum) < 1:
            raise RuntimeError(
                "refusing to boot: BENCHWEAVE_TRUST_MINIMUM_SEQUENCE must be an "
                "integer >= 1 (the recorded cutover — the lowest fingerprint-list "
                "sequence this gateway accepts)"
            )
        minimum_sequence = int(minimum)
    return TrustProvisioning(
        verifier_pem=verifier_pem,
        metadata_path=registry_dir / METADATA_FILENAME,
        signature_path=registry_dir / SIGNATURE_FILENAME,
        minimum_sequence=minimum_sequence,
        floor_path=work_root / FLOOR_FILENAME,
    )


def registry_session_from_env(data_dir: Path) -> RegistrySession | None:
    """The fixture resolver session from the environment (Task 7 carry).

    ``BENCHWEAVE_REGISTRY_DIR`` overrides the registry root (default: the
    repository ``fixtures/registry``). A root that does not carry the
    origin-main trust root yields ``None`` — the documented fail-closed
    ``not_ready`` posture for the two registry change kinds in stripped
    deployments (an explicitly wrong root refuses at first use, never
    silently here). The session's work root lives under ``data_dir`` (the
    DB's parent directory), so a deployment's single writable root stays
    the data directory. ``now_ns`` is the real wall clock: status gates
    judge expiry against it, not a frozen test instant.

    ``BENCHWEAVE_ENV=production`` puts the resolver in production posture
    (no development origins). ``BENCHWEAVE_TRUST_VERIFIER`` arms trust-root
    verification; a refused root then refuses the boot with a handled
    message, the same posture as the production secret refusal — a gateway
    that cannot verify its trust root must stay loudly down, never boot on
    whatever PEM sits at the keys path.
    """
    registry_dir = Path(os.environ.get("BENCHWEAVE_REGISTRY_DIR", str(_DEFAULT_REGISTRY)))
    if not (registry_dir / "keys" / "main.pub.pem").is_file():
        return None
    work_root = data_dir / "registry"
    trust = _trust_provisioning_from_env(registry_dir, work_root)
    production = os.environ.get("BENCHWEAVE_ENV") == PRODUCTION_ENV_VALUE
    try:
        return build_registry_session(
            registry_dir, work_root, now_ns=time.time_ns, production=production, trust=trust
        )
    except AuthenticityRejected as error:
        raise RuntimeError(
            "refusing to boot: the registry trust root was refused "
            f"({error.reason}) — BENCHWEAVE_TRUST_VERIFIER is provisioned, so the "
            "origin root is trusted only when the signed fingerprint list "
            "verifies and names it active; see the operator guide's "
            "trust-root provisioning section"
        ) from error


def build(*, supervision_armed: bool = False) -> FastAPI:
    """Compose the gateway from ``BENCHWEAVE_*`` environment inputs.

    ``supervision_armed`` (issue #422 inc3) is the serve-only arm flag
    (record §3.2's F4 fold): the serve CLI passes True before
    ``uvicorn.run``; no other production caller passes it, so the
    demo/evidence compositions (and the suites) boot the real lifespan
    with NO supervision surface. It is deliberately NOT an environment
    variable — a deploy must not be able to arm the doorbell on a
    composition that was not spawned as the serve command."""
    db_path = os.environ["BENCHWEAVE_DB"]
    fixtures_raw = os.environ.get("BENCHWEAVE_FIXTURES")
    fixtures = Path(fixtures_raw if fixtures_raw is not None else str(_DEFAULT_FIXTURES))
    if not fixtures.is_dir():
        # In a wheel install the repo-relative default resolves into the
        # environment's site-packages parent, where no lattice exists (the
        # execution fixtures are deliberately not vendored — they are
        # operator-supplied input). Fail fast naming the knob instead of
        # booting toward a cryptic downstream error.
        #
        # The path is printed ONLY when it is our own default: when the knob
        # was set, the path is env-file content and can carry a secret in value
        # position (#629). Naming the knob is what the operator needs anyway.
        shown = (
            f"the built-in path {fixtures} does not exist"
            if fixtures_raw is None
            else "BENCHWEAVE_FIXTURES does not name a directory"
        )
        raise RuntimeError(
            f"benchweave: fixtures directory not found: {shown} — set "
            "BENCHWEAVE_FIXTURES to your bench/procedure/policy lattice"
        )
    secret = os.environ.get("BENCHWEAVE_SECRET", _DEFAULT_SECRET.decode()).encode()
    _require_production_secret(secret)
    # The registry session — and with it the trust-root verification (issue
    # #228, CR-40) — composes BEFORE the store is opened: a gateway whose
    # trust root is refused touches nothing, the secret posture's own
    # "a refused boot leaves no file behind". The session needs no store.
    session = registry_session_from_env(Path(db_path).parent)
    store = Store.open(db_path, check_same_thread=False)
    content = ContentStore(store)
    if session is None:
        # M2 (review): make the fail-closed posture observable at build
        # time — a silent capability downgrade is indistinguishable from
        # "the admin kinds work" until the first refusal.
        print(
            "benchweave: no fixture registry root — the registry admin "
            "change kinds stay not_ready (fail-closed)",
            file=sys.stderr,
        )
    return create_app(
        store=store,
        content=content,
        secret=secret,
        limits=_limits_from_env(),
        gateway_id="gw-app-entry",
        fixtures_dir=fixtures,
        now_iso=_now_iso,
        now_epoch=_now_epoch,
        # Task 7 carry: the fixture resolver session (None keeps the WP07
        # fail-closed not_ready posture where no registry root exists).
        registry_session=session,
        # G2a: the browser UI composes by default (F2); BENCHWEAVE_UI=0
        # leaves it absent (never registered, not stubbed).
        ui_enabled=_ui_enabled_from_env(),
        supervision_armed=supervision_armed,
    )


def __getattr__(name: str) -> Any:
    """Lazy ``app``: composing happens at attribute access, never at import."""
    if name == "app":
        built = build()
        globals()["app"] = built
        return built
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
