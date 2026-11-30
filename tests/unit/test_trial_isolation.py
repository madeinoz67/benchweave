# tests/unit/test_trial_isolation.py
"""Slice 6 (issue #228) CR-46: the isolated evaluation posture.

Trial or evaluation of a plugin from an untrusted or newly-verified
publisher runs only under an enforced isolation posture at least equivalent
to the deployed unit's hardening — never with the operator's own authority.
The untrusted-trial entry point
(``benchweave.trial.run_untrusted_trial``) verifies the EFFECTIVE posture at
launch and refuses to start, naming what is missing, when any required
marker is absent.

The entry point takes no posture override: a caller cannot assert a posture
it does not have. The rehearsal environment is presented through the
private probe seam (``monkeypatch``), the way the tree's other loaders'
clocks are carried in tests; the refusal arm runs the REAL probes.

The probes are platform-sensitive code: a platform with no effective uid
or no executable memory-protection flag cannot prove those markers, and
the probe reports them ABSENT (the gate fails closed). ``trial.py`` branches
through ``getattr``, so the Windows text probe cannot see it; the two arms
whose expected answer depends on the platform are therefore marked
``wincore`` and ride the Windows evidence lane, with the expectation
derived from the identity and the platform rather than restated from the
probe.

author: Stephen Eaton
"""

from __future__ import annotations

import inspect
import mmap
import os
import sys
from pathlib import Path

import pytest

from benchweave import trial
from benchweave.trial import IsolationRefused, run_untrusted_trial

MARKERS = ("unprivileged_identity", "read_only_filesystem", "no_write_exec_memory")
_PROBE_FOR = {
    "unprivileged_identity": "_probe_unprivileged_identity",
    "read_only_filesystem": "_probe_read_only_filesystem",
    "no_write_exec_memory": "_probe_no_write_exec_memory",
}


def _rehearsal_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Present the protected rehearsal environment through the probe seam."""
    monkeypatch.setattr(trial, "_probe_unprivileged_identity", lambda: True)
    monkeypatch.setattr(trial, "_probe_read_only_filesystem", lambda root: True)
    monkeypatch.setattr(trial, "_probe_no_write_exec_memory", lambda: True)


def _effective_uid() -> int | None:
    """The effective uid, or ``None`` on a platform that has none."""
    geteuid = getattr(os, "geteuid", None)
    return None if geteuid is None else int(geteuid())


def _direct_wx_attempt_refused() -> bool:
    """A direct W+X mapping attempt: refused, allowed, or not attemptable.

    Not attemptable (no executable protection flag on this platform)
    counts as ``False``: nothing was refused.
    """
    prot_exec = getattr(mmap, "PROT_EXEC", None)
    if prot_exec is None:
        return False
    try:
        mapping = mmap.mmap(-1, 4096, prot=mmap.PROT_READ | mmap.PROT_WRITE | prot_exec)
    except (OSError, ValueError):
        return True
    mapping.close()
    return False


def test_trial_refuses_without_isolation(tmp_path: Path) -> None:
    """F3's refusal arm, on the REAL probes: the flow does not start unprotected.

    ``tmp_path`` is a directory this identity owns and can write — a
    workstation posture, not the deployed unit's read-only filesystem. The
    trial refuses, names what is missing, and the plugin evaluation never
    runs.
    """
    ran: list[str] = []

    def evaluate() -> str:
        ran.append("plugin code executed")
        return "evaluated"

    with pytest.raises(IsolationRefused) as exc:
        run_untrusted_trial(evaluate, code_root=tmp_path)
    assert exc.value.reason == "trial_isolation_missing"
    assert "read_only_filesystem" in exc.value.missing
    # The refusal names every missing marker and nothing that is present.
    assert set(exc.value.missing) <= set(MARKERS)
    assert all(name in str(exc.value) for name in exc.value.missing)
    assert ran == []  # the KILL direction: the flow never started


@pytest.mark.parametrize("marker", MARKERS)
def test_refusal_names_each_missing_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    """One marker missing is enough to refuse, and exactly that one is named."""
    _rehearsal_environment(monkeypatch)
    monkeypatch.setattr(trial, _PROBE_FOR[marker], lambda *args: False)
    ran: list[str] = []
    with pytest.raises(IsolationRefused) as exc:
        run_untrusted_trial(lambda: ran.append("ran"), code_root=tmp_path)
    assert exc.value.missing == (marker,)
    assert ran == []


def test_refusal_names_all_markers_when_nothing_is_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for attribute in _PROBE_FOR.values():
        monkeypatch.setattr(trial, attribute, lambda *args: False)
    with pytest.raises(IsolationRefused) as exc:
        run_untrusted_trial(lambda: None, code_root=tmp_path)
    assert exc.value.missing == MARKERS


def test_trial_runs_under_the_protected_rehearsal_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F3's run arm: with every marker effective the evaluation runs."""
    _rehearsal_environment(monkeypatch)
    calls: list[str] = []

    def evaluate() -> str:
        calls.append("ran")
        return "evaluation-result"

    result = run_untrusted_trial(evaluate, code_root=tmp_path)
    assert result == "evaluation-result"
    assert calls == ["ran"]


def test_entry_point_offers_no_posture_override() -> None:
    """No caller-asserted posture: the gate is verified, never declared.

    A ``posture`` or ``isolation`` keyword would be the skip-with-reason
    escape the design forbids — a caller could claim protection it does not
    have.
    """
    parameters = inspect.signature(run_untrusted_trial).parameters
    assert list(parameters) == ["evaluate", "code_root"]
    assert all(
        parameter.kind is not inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )


def test_real_read_only_probe_reports_a_writable_root_missing(tmp_path: Path) -> None:
    """The real filesystem probe. A directory this identity owns and may
    write is not read-only (the marker is missing) on any host."""
    owned = tmp_path / "owned"
    owned.mkdir(mode=0o700)
    assert trial._probe_read_only_filesystem(owned) is False


@pytest.mark.wincore
def test_real_read_only_probe_agrees_with_the_kernel_on_a_locked_root(tmp_path: Path) -> None:
    """The read-only direction, with the expectation derived independently.

    The expected answer comes from the identity and the platform, never
    from asking ``os.access`` again (that would only restate the probe).
    POSIX mode bits make a ``0o555`` directory read-only for an
    unprivileged identity; root bypasses mode bits, so there the marker is
    honestly missing; a platform whose mode bits do not reach the ACL
    keeps it writable. The probe must report exactly that on each.

    Platform-sensitive, so it rides the Windows evidence lane.
    """
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o555)
    try:
        euid = _effective_uid()
        expected = sys.platform != "win32" and euid is not None and euid != 0
        assert trial._probe_read_only_filesystem(locked) is expected
    finally:
        locked.chmod(0o700)


@pytest.mark.wincore
def test_real_probes_are_effective_not_declared() -> None:
    """Each real probe reads the running process, never a constant.

    Platform-sensitive (the identity notion and the memory-protection flags
    differ), so it rides the Windows evidence lane. Where the platform has
    no effective uid, or no executable protection flag, the marker cannot
    be proven and the probe reports it ABSENT: the gate fails closed.
    """
    euid = _effective_uid()
    assert trial._probe_unprivileged_identity() is (euid is not None and euid != 0)
    # A W+X mapping either is refused here or is not; the probe must agree
    # with a direct attempt, which makes a hardcoded True impossible.
    assert trial._probe_no_write_exec_memory() is _direct_wx_attempt_refused()


def test_isolation_refused_is_a_value_error_with_a_stable_reason() -> None:
    """The refusal joins the tree's named-refusal family (a ``ValueError``)."""
    refused = IsolationRefused(("read_only_filesystem",))
    assert isinstance(refused, ValueError)
    assert refused.reason == "trial_isolation_missing"
    assert refused.missing == ("read_only_filesystem",)


def test_require_trial_isolation_returns_the_effective_posture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate is usable on its own by a caller composing its own evaluation."""
    _rehearsal_environment(monkeypatch)
    posture = trial.require_trial_isolation(code_root=tmp_path)
    assert posture.unprivileged_identity is True
    assert posture.read_only_filesystem is True
    assert posture.no_write_exec_memory is True
    assert posture.missing == ()
