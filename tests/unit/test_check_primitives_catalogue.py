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
import os
import re
import sys
from collections.abc import Callable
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


# --- Hardening arms (issue #737) --------------------------------------------
#
# The arms below hold the checker to one line per problem, to a named refusal
# for an input it cannot examine, and to a string-typed contract for every
# value it compares or formats. Each new arm was run against the pre-fix
# checker (blob 8e9fc998) to record its red; where an interpreter differs, the
# docstring names which interpreter the red belongs to.

CATALOGUE_TEXT = """\
owner: Owner
review: every six months
next_review: '2027-06-04'
primitives:
  - id: thing
    group: runtime
    name: Thing
    summary: A thing.
    roots: [src/]
    code: [src/a.py]
    docs: []
    adrs: []
"""

MAP_TEXT = """\
| Subsystem | Packages | What it owns |
|---|---|---|
| Thing | `src/` | a thing |
"""


def _catalogue(
    *,
    entry_id: str = "thing",
    entry_name: str = "Thing",
    summary: str = "A thing.",
    roots: str = "[src/]",
    code: str = "[src/a.py]",
    docs: str = "[]",
    adrs: str = "[]",
) -> str:
    """A one-entry catalogue whose fields are the YAML scalars given."""
    return (
        "owner: Owner\n"
        "review: every six months\n"
        "next_review: '2027-06-04'\n"
        "primitives:\n"
        f"  - id: {entry_id}\n"
        "    group: runtime\n"
        f"    name: {entry_name}\n"
        f"    summary: {summary}\n"
        f"    roots: {roots}\n"
        f"    code: {code}\n"
        f"    docs: {docs}\n"
        f"    adrs: {adrs}\n"
    )


def _plant(root: Path, catalogue: str | None = None, map_text: str | None = None) -> Any:
    """A tree the checker can run over, and the loaded module pointed at it."""
    internal = root / "docs" / "internal"
    internal.mkdir(parents=True, exist_ok=True)
    catalogue_path = internal / "primitives.yaml"
    catalogue_path.write_text(CATALOGUE_TEXT if catalogue is None else catalogue, encoding="utf-8")
    map_path = internal / "architecture-map.md"
    map_path.write_text(MAP_TEXT if map_text is None else map_text, encoding="utf-8")
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "a.py").write_text("", encoding="utf-8")
    module = _load()
    module.CATALOGUE = catalogue_path
    module.ARCHITECTURE_MAP = map_path
    module.ROOT = root
    return module


def _physical_lines(text: str) -> list[str]:
    """The lines a log reader ends on LF, CRLF or CR.

    ``str.splitlines()`` also ends a line on characters a reader does not, and a
    split on LF alone cannot see that a bare CR forges a line for a CR reader.
    """
    lines = re.split(r"\r\n|\r|\n", text)
    return lines[:-1] if lines[-1] == "" else lines


def _run(
    module: Any, capsys: pytest.CaptureFixture[str], expected: int
) -> tuple[list[str], list[str]]:
    """``main``'s two streams, held to the one-line log contract first."""
    code = module.main([])
    captured = capsys.readouterr()
    assert code == expected, captured.err
    out = _physical_lines(captured.out)
    err = _physical_lines(captured.err)
    for line in out + err:
        assert not line.startswith(("::", "##[")), line
        assert line.isprintable(), line
    return out, err


def _line_starting(lines: list[str], prefix: str | tuple[str, ...]) -> str:
    matching = [line for line in lines if line.startswith(prefix)]
    assert len(matching) == 1, lines
    return matching[0]


def _may_still_search(directory: Path) -> bool:
    """True when a listing of ``directory`` opens, whatever its mode says."""
    try:
        with os.scandir(directory):
            return True
    except PermissionError:
        return False


def _append_a_non_utf8_byte(path: Path) -> None:
    path.write_bytes(path.read_bytes() + b"\n# caf\xe9\n")


def _nest_past_the_loader_limit(path: Path) -> None:
    depth = 2000
    path.write_text(
        path.read_text(encoding="utf-8") + f"padding: {'[' * depth}{']' * depth}\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("target", "corrupt", "named"),
    [
        ("catalogue", _append_a_non_utf8_byte, "not UTF-8"),
        ("map", _append_a_non_utf8_byte, "not UTF-8"),
        ("catalogue", _nest_past_the_loader_limit, "nested too deeply"),
    ],
    ids=["catalogue-not-utf8", "map-not-utf8", "catalogue-too-deep"],
)
def test_an_input_the_loader_cannot_read_is_named_not_a_traceback(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    target: str,
    corrupt: Callable[[Path], None],
    named: str,
) -> None:
    """Red at base on every interpreter: ``main`` raised out of the loader.

    At head it exits 2 with one named line and no traceback.
    """
    module = _plant(tmp_path)
    corrupt(module.CATALOGUE if target == "catalogue" else module.ARCHITECTURE_MAP)
    out, err = _run(module, capsys, 2)
    assert out == []
    assert len(err) == 1, err
    assert err[0].startswith("primitives-catalogue: cannot "), err[0]
    assert named in err[0], err[0]


def test_a_listed_path_with_a_component_the_filesystem_will_not_examine_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Red on Python 3.13, the test interpreter: ``exists`` raised and ``main``
    ended as a traceback. A pin on 3.14 and later, where the probe answers False
    and the base checker already names a missing path."""
    too_long = "src/" + "a" * 300
    module = _plant(tmp_path, _catalogue(code=f'["src/a.py", "{too_long}"]'))
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry thing: code: ")
    assert too_long in line, line
    assert "cannot examine path" in line or "missing path" in line, line


def test_a_listed_path_whose_whole_length_the_filesystem_will_not_examine_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Red on Python 3.13 and a pin on 3.14 and later, like the arm above."""
    too_long = "src/" + "/".join(["a" * 200] * 6)
    module = _plant(tmp_path, _catalogue(code=f'["src/a.py", "{too_long}"]'))
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry thing: code: ")
    assert too_long in line, line
    assert "cannot examine path" in line or "missing path" in line, line


def test_a_listed_path_under_a_directory_the_process_may_not_search_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Red on Python 3.13 and a pin on 3.14 and later, like the arm above.

    ``PermissionError`` is one class inside ``OSError``, so the arm holds the
    handler to the class and not to one errno. The input needs POSIX mode bits:
    where this process can still search a mode-000 directory the arm skips.
    """
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "a.py").write_text("", encoding="utf-8")
    module = _plant(tmp_path, _catalogue(code='["src/a.py", "locked/a.py"]'))
    locked.chmod(0o000)
    try:
        if _may_still_search(locked):
            pytest.skip("this process may search a mode-000 directory")
        _out, err = _run(module, capsys, 1)
        line = _line_starting(err, "ERROR: entry thing: code: ")
        assert "locked/a.py" in line, line
        assert "cannot examine path" in line or "missing path" in line, line
    finally:
        locked.chmod(0o700)


def test_a_listed_path_holding_a_nul_is_named_on_every_interpreter(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Red at base on every interpreter: ``_resolve`` raised ``ValueError``,
    which is not an ``OSError``, so an OSError-only handler leaves it red."""
    module = _plant(tmp_path, _catalogue(code='["src/a.py", "a\\0b"]'))
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry thing: code: ")
    assert "cannot examine path a\\x00b" in line, line
    assert "embedded null character" in line, line
    assert "\x00" not in line, line


@pytest.mark.parametrize("field", ["id", "group", "name", "summary"])
def test_a_non_string_entry_scalar_is_refused_by_field_name(tmp_path: Path, field: str) -> None:
    """Red at base: a non-string scalar exited 0 clean (``id``, ``group`` and
    ``summary``) or was caught for the wrong reason (``name``)."""
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(_data([_entry(**{field: 123})]), tmp_path, ["Thing"])
    assert any(f"'{field}' must be a string, not int" in error for error in errors), errors


@pytest.mark.parametrize("field", ["owner", "next_review"])
def test_a_non_string_catalogue_metadata_scalar_is_refused_by_field_name(
    tmp_path: Path, field: str
) -> None:
    """Red at base: a non-string owner or next_review exited 0 clean. ``review``
    is not typed because this checker never reads it."""
    module = _load()
    _seed(tmp_path)
    data = _data([_entry()], **{field: 123})
    errors, _ = module.check_catalogue(data, tmp_path, ["Thing"])
    assert any(f"'{field}' must be a string, not int" in error for error in errors), errors


def test_two_entries_with_a_non_string_id_are_both_refused(tmp_path: Path) -> None:
    """Red at base: two entries with ``id: 123`` exited 0 clean."""
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(_data([_entry(id=123), _entry(id=123)]), tmp_path, ["Thing"])
    typed = [error for error in errors if "'id' must be a string, not int" in error]
    assert len(typed) == 2, errors


@pytest.mark.parametrize("field", ["code", "docs", "adrs"])
def test_a_falsy_non_list_path_field_is_refused(tmp_path: Path, field: str) -> None:
    """Red at base: ``entry.get(field) or []`` let a falsy non-list slip clean."""
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(_data([_entry(**{field: 0})]), tmp_path, ["Thing"])
    assert any(f"'{field}' must be a list" in error for error in errors), errors


def test_an_empty_or_absent_optional_path_field_stays_allowed(tmp_path: Path) -> None:
    """A pin, not a red arm: the committed catalogue and the clean arm rely on
    empty ``docs``/``code``/``adrs``, and the contract keeps them allowed."""
    module = _load()
    _seed(tmp_path)
    errors, warnings = module.check_catalogue(
        _data([_entry(code=[], docs=[], adrs=[])]), tmp_path, ["Thing"]
    )
    assert (errors, warnings) == ([], [])
    absent = _entry()
    for field in ("code", "docs", "adrs"):
        del absent[field]
    errors, warnings = module.check_catalogue(_data([absent]), tmp_path, ["Thing"])
    assert (errors, warnings) == ([], [])


def test_a_non_list_roots_is_one_finding_not_three(tmp_path: Path) -> None:
    """Red at base: ``roots: 5`` printed three lines for one defect."""
    module = _load()
    _seed(tmp_path)
    errors, _ = module.check_catalogue(_data([_entry(roots=5)]), tmp_path, ["Thing"])
    roots_lines = [error for error in errors if "'roots'" in error]
    assert len(roots_lines) == 1, errors
    assert "'roots' must be a non-empty list" in roots_lines[0]


ANNOTATION = "::error::title=forged,::forged annotation"
STOP_COMMAND = "::stop-commands::ab12cd34"


def test_an_id_holding_a_line_break_cannot_start_a_workflow_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Holds the ``missing required field`` line, whose label is the raw id.
    Red at base: its second line started with the stop-commands token."""
    module = _plant(tmp_path, _catalogue(entry_id=f'"alpha\\n{STOP_COMMAND}"', summary="''"))
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry alpha")
    assert "missing required field 'summary'" in line, line
    assert STOP_COMMAND in line, line


def test_a_non_list_roots_holding_a_line_break_cannot_start_a_workflow_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Holds ``'roots' must be a non-empty list``. A red arm."""
    module = _plant(tmp_path, _catalogue(entry_id=f'"alpha\\n{ANNOTATION}"', roots="5"))
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry alpha")
    assert "'roots' must be a non-empty list" in line, line
    assert ANNOTATION in line, line


def test_a_non_list_docs_holding_a_line_break_cannot_start_a_workflow_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Holds ``'docs' must be a list``. A red arm."""
    module = _plant(tmp_path, _catalogue(entry_id=f'"alpha\\n{ANNOTATION}"', docs="5"))
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry alpha")
    assert "'docs' must be a list" in line, line
    assert ANNOTATION in line, line


def test_a_non_string_path_holding_a_line_break_in_the_label_cannot_start_a_workflow_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Holds ``non-string path None``; the path is a repr, the label is raw. A
    red arm."""
    module = _plant(
        tmp_path,
        _catalogue(entry_id=f'"alpha\\n{ANNOTATION}"', code='["src/a.py", null]'),
    )
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry alpha")
    assert "non-string path None" in line, line
    assert ANNOTATION in line, line


def test_an_escaping_path_holding_a_line_break_cannot_start_a_workflow_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Holds ``path escapes the repository root: {rel}``, where ``rel`` is raw. A
    red arm."""
    module = _plant(
        tmp_path,
        _catalogue(
            entry_id=f'"alpha\\n{ANNOTATION}"',
            code='["src/a.py", "../out\\n' + ANNOTATION + '"]',
        ),
    )
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry alpha")
    assert "escapes the repository root" in line, line
    assert ANNOTATION in line, line


def test_a_missing_path_holding_a_line_break_cannot_start_a_workflow_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Holds ``missing path {rel}``, where ``rel`` is raw. A red arm."""
    module = _plant(
        tmp_path,
        _catalogue(code='["src/a.py", "gone\\n' + ANNOTATION + '"]'),
    )
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry thing: code: missing path gone")
    assert ANNOTATION in line, line


def test_a_bare_cr_in_a_value_cannot_start_a_workflow_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A CR forges a line for a reader that ends a line on CR or LF, which a
    GitHub Actions runner is. Red at base, and invisible to an LF-only split."""
    module = _plant(
        tmp_path,
        _catalogue(code='["src/a.py", "gone\\r' + ANNOTATION + '"]'),
    )
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry thing: code: missing path gone")
    assert ANNOTATION in line, line


@pytest.mark.parametrize(
    ("escape", "character"),
    [
        ("\\x0b", "\x0b"),
        ("\\N", "\x85"),
        ("\\L", " "),
        ("\\P", " "),
    ],
    ids=["vertical-tab", "nel", "line-separator", "paragraph-separator"],
)
def test_a_unicode_line_break_in_a_value_cannot_reach_the_log_raw(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    escape: str,
    character: str,
) -> None:
    """Red at base: the character printed raw, so the line was not printable and
    a splitlines reader saw a new line."""
    module = _plant(
        tmp_path,
        _catalogue(code=f'["src/a.py", "gone{escape}' + ANNOTATION + '"]'),
    )
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry thing: code: missing path gone")
    assert character not in line, line
    assert ANNOTATION in line, line


UNPRINTABLES = [
    ("\\e", "\x1b"),
    ("\\x7f", "\x7f"),
    ("\\0", "\x00"),
    ("\\v", "\x0b"),
    ("\\t", "\t"),
    ("\\u0001", "\x01"),
    ("\\u202e", "‮"),
    ("\\u200b", "​"),
    ("\\N", "\x85"),
    ("\\L", " "),
]


@pytest.mark.parametrize(
    ("escape", "character"), UNPRINTABLES, ids=[escape for escape, _ in UNPRINTABLES]
)
def test_an_unprintable_character_in_a_value_cannot_reach_the_log_raw(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    escape: str,
    character: str,
) -> None:
    """Red at base: the loader put every character into the value and the line
    printed it raw. ``str.isprintable()`` rejects the controls, the Unicode line
    separators and the format characters, not only C0."""
    module = _plant(tmp_path, _catalogue(code=f'["src/a.py", "gone{escape}end"]'))
    _out, err = _run(module, capsys, 1)
    line = _line_starting(
        err,
        (
            "ERROR: entry thing: code: cannot examine path gone",
            "ERROR: entry thing: code: missing path gone",
        ),
    )
    assert character not in line, line
    assert line.isprintable(), line


def test_a_refusal_whose_own_text_spans_lines_prints_as_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PyYAML quotes a window of the source and the catalogue's path, and joins
    the parts with line breaks. Red at base: one refusal printed as several
    physical lines."""
    broken = (
        "owner: Owner\nreview: every six months\nnext_review: '2027-06-04'\nprimitives: [unclosed\n"
    )
    module = _plant(tmp_path, broken)
    out, err = _run(module, capsys, 2)
    assert out == []
    assert len(err) == 1, err
    assert err[0].startswith("primitives-catalogue: cannot parse "), err[0]


def test_a_warning_line_is_one_printable_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: the warning formats the name with ``repr``, which
    already escapes a break. It holds the WARN path to the same contract."""
    module = _plant(tmp_path, _catalogue(entry_name=f'"Thing\\n{ANNOTATION}"'))
    out, err = _run(module, capsys, 1)
    line = _line_starting(out, "WARN: ")
    assert "has no architecture-map row" in line, line
    assert ANNOTATION in line, line
