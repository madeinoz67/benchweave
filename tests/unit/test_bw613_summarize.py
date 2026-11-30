"""Issue #704: the #613 summariser must not report a dropped arm as green.

The matrix is fixed in code (``ROWS`` x ``CONDITIONS``), so a cell with
zero attempts is a lost arm, never an optional one. A probe run directory
carries ``probe.json`` with ``{"kind": "probe"}``: its structural zeros are
expected, and a broken marker never exempts one.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "investigations" / "613" / "summarize.py"
ROWS = (1, 2, 3, 4)
CONDITIONS = ("baseline", "loaded")


def _summarizer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bw613_summarize", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _record(row: int, condition: str) -> dict[str, Any]:
    return {
        "trial_id": f"trial-r{row}-{condition}",
        "row": row,
        "test_id": f"test-r{row}",
        "outcome": "passed",
        "failure_signature_class": None,
        "load_profile": {"condition": condition, "generators": 0},
        "elapsed": {"test_case_time_s": 1.0, "gates_wall_s": 2.0},
    }


def _run_dir(
    tmp_path: Path,
    missing: set[tuple[int, str]],
    marker: dict[str, Any] | None,
) -> Path:
    run = tmp_path / "run"
    run.mkdir()
    (run / "environment.json").write_text(
        json.dumps({"venue": "unit", "image": "unit-image"}), encoding="utf-8"
    )
    records = [
        _record(row, condition)
        for row in ROWS
        for condition in CONDITIONS
        if (row, condition) not in missing
    ]
    (run / "records.jsonl").write_text(
        "\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8"
    )
    if marker is not None:
        (run / "probe.json").write_text(json.dumps(marker), encoding="utf-8")
    return run


def _summarize_run(
    tmp_path: Path,
    missing: set[tuple[int, str]],
    marker: dict[str, Any] | None = None,
) -> tuple[int, str]:
    module = _summarizer()
    run = _run_dir(tmp_path, missing, marker)
    output = tmp_path / "summary.md"
    code = module.main([str(run), "--markdown", str(output)])
    return code, output.read_text(encoding="utf-8")


def test_clean_matrix_exits_zero_and_renders_every_row(tmp_path: Path) -> None:
    code, text = _summarize_run(tmp_path, set())
    assert code == 0
    for row in ROWS:
        for condition in CONDITIONS:
            assert f"| row{row} | {condition} | 1 |" in text
    assert "MISSING ARM" not in text


def test_one_dropped_arm_is_flagged_and_exits_non_zero(tmp_path: Path) -> None:
    code, text = _summarize_run(tmp_path, {(1, "loaded")})
    assert code == 1
    assert "MISSING ARM: `row1-loaded` (row 1, condition loaded)" in text


def test_two_dropped_arms_are_both_flagged_and_the_rest_renders(tmp_path: Path) -> None:
    code, text = _summarize_run(tmp_path, {(2, "baseline"), (4, "loaded")})
    assert code == 1
    assert "MISSING ARM: `row2-baseline` (row 2, condition baseline)" in text
    assert "MISSING ARM: `row4-loaded` (row 4, condition loaded)" in text
    assert "| row1 | baseline | 1 |" in text
    assert "| row3 | loaded | 1 |" in text


def test_probe_marker_exempts_structural_zeros(tmp_path: Path) -> None:
    code, text = _summarize_run(tmp_path, {(1, "loaded"), (2, "loaded")}, {"kind": "probe"})
    assert code == 0
    assert "MISSING ARM" not in text


def test_a_wrong_kind_marker_does_not_exempt(tmp_path: Path) -> None:
    code, text = _summarize_run(tmp_path, {(3, "baseline")}, {"kind": "measurement"})
    assert code == 1
    assert "MISSING ARM: `row3-baseline` (row 3, condition baseline)" in text


def test_an_unreadable_marker_does_not_exempt(tmp_path: Path) -> None:
    module = _summarizer()
    run = _run_dir(tmp_path, {(2, "loaded")}, None)
    (run / "probe.json").write_text("{not json", encoding="utf-8")
    output = tmp_path / "summary.md"
    assert module.main([str(run), "--markdown", str(output)]) == 1
    assert "MISSING ARM: `row2-loaded` (row 2, condition loaded)" in output.read_text(
        encoding="utf-8"
    )
