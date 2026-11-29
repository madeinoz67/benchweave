"""ADR 0661 F4 (issue #661): the documented formatter command, root CI and
the gate wrapper are one command.

author: Stephen Eaton

Each surface is compared against ``scripts/gate.py:FORMAT_CHECK``, so the
listed gate and the enforced gate cannot drift apart again. The Orca worker
brief is a separate, out-of-repo change; this test covers the three surfaces
this repository owns.
"""

from __future__ import annotations

import importlib.util
import re
import shlex
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "scripts" / "gate.py"


def _load_gate() -> Any:
    spec = importlib.util.spec_from_file_location("gate_wrapper_alignment", GATE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _squash(text: str) -> str:
    """Fold YAML folded-scalar joins and Markdown backslash continuations so a
    command written across lines compares equal to its one-line form."""
    return re.sub(r"\s+", " ", text.replace("\\\n", " ")).strip()


def _format_command() -> str:
    """The wrapper's argv rendered as a shell command — the form CI and the
    guide write, so single quotes arrive where the shell needs them."""
    command: list[str] = _load_gate().FORMAT_CHECK
    return shlex.join(command)


def test_ci_format_step_runs_the_wrapper_command() -> None:
    ci = _squash((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert _format_command() in ci, "ci.yml Format check drifted from scripts/gate.py"


def test_development_guide_documents_the_wrapper_command() -> None:
    doc = _squash((ROOT / "docs/development.md").read_text(encoding="utf-8"))
    assert _format_command() in doc, "docs/development.md drifted from scripts/gate.py"


def test_dps150_keeps_its_own_format_check() -> None:
    """ADR 0661 F3: the independent DPS-150 gate retains its current command."""
    workflow = _squash((ROOT / ".github/workflows/device-plugins.yml").read_text(encoding="utf-8"))
    assert "uv run --locked --offline ruff format --check ." in workflow
