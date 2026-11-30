# src/benchweave/trial.py
"""The untrusted-trial entry point and its isolation gate (CR-46, issue #228).

Trial or evaluation of a plugin from an untrusted or newly-verified
publisher runs only under an enforced isolation posture at least equivalent
to the deployed unit's hardening — never with the operator's own authority.
:func:`run_untrusted_trial` verifies the EFFECTIVE posture at launch and
refuses to start, naming what is missing, when any required marker is
absent. The markers are the deployed unit's rehearsed preconditions
(``deploy/PERMISSIONS-REVIEW.md`` §3): an unprivileged identity
(``User=``), a read-only filesystem posture (``ProtectSystem=strict``) and
an executable-memory restriction (``MemoryDenyWriteExecute=``).

The entry point takes no posture override. A caller cannot assert a
protection it does not have: the posture is probed from the running
process, never declared. The probes are private module functions so a
rehearsal environment can present a protected posture in tests (the tree's
``monkeypatch`` seam); nothing in the public surface accepts one.

This is execution posture, not an admission gate. What admission verifies
is unchanged (CR-13 held, Q12): the detection gap — a plugin's intent — is
compensated by publishing-process controls, never by admission semantics.
The gate bounds the blast radius of executing code that was never
verified for intent; it does not make that code trustworthy.

author: Stephen Eaton
"""

from __future__ import annotations

import mmap
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

#: The required isolation markers, in the order the deployed unit declares
#: them and the order a refusal names them.
ISOLATION_MARKERS: tuple[str, ...] = (
    "unprivileged_identity",
    "read_only_filesystem",
    "no_write_exec_memory",
)


@dataclass(frozen=True)
class IsolationPosture:
    """The effective isolation posture of the running process.

    Each field is the result of a probe against the running process, so the
    posture is observed rather than declared.
    """

    unprivileged_identity: bool
    read_only_filesystem: bool
    no_write_exec_memory: bool

    @property
    def missing(self) -> tuple[str, ...]:
        """The required markers that are NOT effective, in declared order."""
        return tuple(name for name in ISOLATION_MARKERS if not getattr(self, name))


class IsolationRefused(ValueError):
    """The trial refused to start; ``missing`` names every absent marker.

    ``reason`` is the stable machine name ``trial_isolation_missing``; the
    message carries the same name and every missing marker, so a log line
    says exactly which protection the deployment lacks. This is execution
    posture, not admission semantics (CR-13 held, Q12): what admission
    verifies is unchanged, and a plugin's intent is compensated by
    publishing-process controls, never by this gate.
    """

    reason = "trial_isolation_missing"

    def __init__(self, missing: tuple[str, ...]) -> None:
        super().__init__(f"{self.reason}: {', '.join(missing)}")
        self.missing = missing


def _default_code_root() -> Path:
    """The directory holding the ``benchweave`` package.

    Under the deployed unit this is the read-only code checkout
    (``ProtectSystem=strict`` makes everything but the data dir read-only).
    """
    return Path(__file__).resolve().parent.parent


def _probe_unprivileged_identity() -> bool:
    """Is the effective identity unprivileged?

    Root is refused. A platform with no effective-uid notion cannot prove
    the marker, so it reports absent — the gate fails closed.
    """
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return False
    return bool(geteuid() != 0)


def _probe_read_only_filesystem(code_root: Path) -> bool:
    """Is the code root read-only for this identity?

    The deployed unit's posture: the code and fixtures are inputs, never
    state. A writable code root means a plugin can tamper with the bytes
    the next run verifies.
    """
    try:
        return not os.access(code_root, os.W_OK)
    except OSError:
        return False


def _probe_no_write_exec_memory() -> bool:
    """Is a writable-and-executable memory mapping refused?

    ``MemoryDenyWriteExecute=`` denies new W+X mappings. The probe attempts
    one: a refusal is the marker's presence. A platform without the
    protection flag cannot prove the marker, so it reports absent.
    """
    prot_exec: int | None = getattr(mmap, "PROT_EXEC", None)
    if prot_exec is None:
        return False
    try:
        mapping = mmap.mmap(-1, 4096, prot=mmap.PROT_READ | mmap.PROT_WRITE | prot_exec)
    except (OSError, ValueError):
        return True
    mapping.close()
    return False


def effective_isolation_posture(*, code_root: Path | None = None) -> IsolationPosture:
    """Probe the running process and report the effective posture."""
    root = _default_code_root() if code_root is None else code_root
    return IsolationPosture(
        unprivileged_identity=_probe_unprivileged_identity(),
        read_only_filesystem=_probe_read_only_filesystem(root),
        no_write_exec_memory=_probe_no_write_exec_memory(),
    )


def require_trial_isolation(*, code_root: Path | None = None) -> IsolationPosture:
    """Refuse unless every required isolation marker is effective.

    Raises :class:`IsolationRefused` naming every missing marker; returns
    the observed posture otherwise. Usable on its own by a caller that
    composes its own evaluation behind the same gate.
    """
    posture = effective_isolation_posture(code_root=code_root)
    if posture.missing:
        raise IsolationRefused(posture.missing)
    return posture


def run_untrusted_trial[T](evaluate: Callable[[], T], *, code_root: Path | None = None) -> T:
    """The untrusted-trial entry point: evaluate a plugin only under isolation.

    ``evaluate`` is the caller's evaluation — whatever loads and exercises
    the plugin (the OTDP loader for a package, the dev-lineage legacy leg,
    the qualification harness). It is NOT called until every required
    isolation marker is verified effective in the running process; with any
    marker absent the trial refuses (:class:`IsolationRefused`, reason
    ``trial_isolation_missing``) and no plugin code runs.

    ``code_root`` is the directory whose read-only posture the gate probes
    (default: the directory holding the ``benchweave`` package).

    There is deliberately no parameter through which a caller asserts a
    posture: the gate is verified, never declared. Run the trial inside the
    deployed unit (or an equivalent hardened service) — see the publishing
    guide's trial section for the deployment requirement.
    """
    require_trial_isolation(code_root=code_root)
    return evaluate()
