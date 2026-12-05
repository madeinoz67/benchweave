"""The primitives catalogue gate (BP-0152 rules 6 and 8).

``scripts/check_primitives_catalogue.py`` proves what a machine can prove
about ``docs/internal/primitives.yaml``: the file parses, every entry has the
required fields, ids are unique, every listed path exists and stays inside
the repository, and every ``docs/internal/architecture-map.md`` row has an
entry. Entries beyond the map are warnings, not findings.

Every arm but the last is in-process against synthetic data. The last arm
runs the real checker over the committed catalogue, so a broken catalogue or
a new architecture-map row without an entry reds here before CI.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_primitives_catalogue.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("primitives_catalogue_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _entry(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "thing",
        "group": "runtime",
        "name": "Thing",
        "summary": "A thing.",
        "roots": ["src/"],
        "code": ["src/a.py"],
        "docs": [],
        "adrs": [],
    }
    base.update(over)
    return base


def _data(entries: list[dict[str, Any]], **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "owner": "Owner",
        "review": "every six months",
        "next_review": "2027-06-04",
        "primitives": entries,
    }
    base.update(over)
    return base


def _seed(root: Path) -> None:
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("", encoding="utf-8")


def test_clean_catalogue_has_no_findings(tmp_path: Path) -> None:
    module = _load()
    _seed(tmp_path)
    errors, warnings = module.check_catalogue(_data([_entry()]), tmp_path, ["Thing"])
    assert errors == []
    assert warnings == []


def test_missing_required_field_is_a_finding(tmp_path: Path) -> None:
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(_data([_entry(summary="")]), tmp_path, ["Thing"])
    assert any("summary" in error for error in errors)


def test_duplicate_id_is_a_finding(tmp_path: Path) -> None:
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(_data([_entry(), _entry()]), tmp_path, ["Thing"])
    assert any("duplicate id 'thing'" in error for error in errors)


def test_missing_path_is_a_finding(tmp_path: Path) -> None:
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(
        _data([_entry(code=["src/missing.py"])]), tmp_path, ["Thing"]
    )
    assert any("missing path src/missing.py" in error for error in errors)


def test_path_escaping_the_root_is_a_finding(tmp_path: Path) -> None:
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(_data([_entry(roots=["../outside"])]), tmp_path, ["Thing"])
    assert any("escapes the repository root" in error for error in errors)


def test_architecture_map_row_without_entry_is_a_finding(tmp_path: Path) -> None:
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(_data([_entry()]), tmp_path, ["Thing", "Missing"])
    assert any("'Missing' has no catalogue entry" in error for error in errors)


def test_entry_beyond_the_map_is_a_warning_not_a_finding(tmp_path: Path) -> None:
    module = _load()
    _seed(tmp_path)
    extra = _entry(id="extra", name="Extra")
    errors, warnings = module.check_catalogue(_data([_entry(), extra]), tmp_path, ["Thing"])
    assert errors == []
    assert any("'Extra' has no architecture-map row" in warning for warning in warnings)


def test_missing_owner_is_a_finding(tmp_path: Path) -> None:
    module = _load()
    _seed(tmp_path)
    data = _data([_entry()])
    del data["owner"]
    errors, _ = module.check_catalogue(data, tmp_path, ["Thing"])
    assert any("owner" in error for error in errors)


def test_empty_primitives_is_a_finding(tmp_path: Path) -> None:
    module = _load()
    errors, _ = module.check_catalogue(_data([]), tmp_path, [])
    assert any("primitives" in error for error in errors)


def test_non_mapping_entry_is_a_finding(tmp_path: Path) -> None:
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(_data([_entry(), "nope"]), tmp_path, ["Thing"])  # type: ignore[list-item]
    assert any("not a mapping" in error for error in errors)


def test_unparseable_catalogue_raises(tmp_path: Path) -> None:
    module = _load()
    broken = tmp_path / "broken.yaml"
    broken.write_text("key: [unclosed\n", encoding="utf-8")
    with pytest.raises(module.CatalogueError):
        module.load_catalogue(broken)


def test_map_parser_reads_only_the_first_table(tmp_path: Path) -> None:
    module = _load()
    path = tmp_path / "map.md"
    path.write_text(
        "# Map\n\n"
        "| Subsystem | Packages | What it owns |\n"
        "|---|---|---|\n"
        "| Alpha | `src/alpha/` | a |\n"
        "| Beta / Gamma | `src/b/` | b |\n"
        "\n"
        "## Next\n\n"
        "| Other | x |\n",
        encoding="utf-8",
    )
    assert module.map_subsystems(path) == ["Alpha", "Beta / Gamma"]


def test_the_committed_catalogue_is_clean() -> None:
    """Self-referential arm: the real catalogue and map must pass."""
    module = _load()
    assert module.main([]) == 0
