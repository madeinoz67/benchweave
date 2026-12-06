"""The primitives catalogue gate (BP-0152 rules 6 and 8).

``scripts/check_primitives_catalogue.py`` proves what a machine can prove
about ``docs/internal/primitives.yaml``: the file parses, every entry has the
required fields, ids are unique, every listed path exists and stays inside
the repository, and every ``docs/internal/architecture-map.md`` row has an
entry. Entries beyond the map are warnings, not findings.

Every arm but one is in-process against synthetic data. That one runs the real
checker over the committed catalogue, so a broken catalogue or a new
architecture-map row without an entry reds here before CI. The arms that follow
it are hardening arms: #737 holds each problem to one named line, #739 holds the
checker to a refusal for a key one mapping gives twice, and #741 holds it to one
named refusal for a scalar whose tag its text cannot fill.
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


# --- A key one mapping gives twice (issue #739) --------------------------------
#
# The arms below hold the checker to a refusal for a key one mapping gives twice,
# and to the loader's own meaning of "twice": the keys are compared as the loader
# builds them, and a key belongs to one mapping and not to the document. Each red
# arm was run against the pre-fix checker (blob 22ddab54) to record its red. The
# pins pass on that checker too, and each docstring names itself as one: none is
# red evidence for the defect.

#: The metadata of ``CATALOGUE_TEXT`` as raw text. ``yaml.safe_dump`` cannot write a
#: key twice, so a catalogue that gives one is written as raw text.
RAW_METADATA = "owner: Owner\nreview: every six months\nnext_review: '2027-06-04'\n"

#: The entry of ``CATALOGUE_TEXT`` as raw text, in three spans: its head, its lines
#: up to ``summary``, and its paths. An arm writes a repeat between them.
RAW_ENTRY_HEAD = "primitives:\n  - id: thing\n"
RAW_ENTRY_BODY = "    group: runtime\n    name: Thing\n    summary: A thing.\n"
RAW_ENTRY_PATHS = "    roots: [src/]\n    code: [src/a.py]\n    docs: []\n    adrs: []\n"


def _raw_entry(after_id: str = "", after_summary: str = "") -> str:
    """The entry of ``CATALOGUE_TEXT``, with lines added after its ``id`` or its ``summary``."""
    return RAW_ENTRY_HEAD + after_id + RAW_ENTRY_BODY + after_summary + RAW_ENTRY_PATHS


#: A key holding a line break, then the text of a workflow command: read from the
#: start of a log line, a runner takes the second line for the command. The escape
#: is the two characters backslash and n, as a catalogue writes it.
BREAKING_KEY = f'"x\\n{ANNOTATION}"'

#: That key, given twice: once before the metadata and once after the entry.
CATALOGUE_WITH_A_REPEATED_BREAKING_KEY = (
    BREAKING_KEY + ": 1\n" + RAW_METADATA + _raw_entry() + BREAKING_KEY + ": 2\n"
)

#: The entry is only a merge of an anchored mapping that gives ``id`` twice.
CATALOGUE_MERGING_A_REPEAT = """\
owner: Owner
review: every six months
next_review: '2027-06-04'
primitives:
  - <<: &b
      id: thing
      id: other
    group: runtime
    name: Thing
    summary: A thing.
    roots: [src/]
    code: [src/a.py]
    docs: []
    adrs: []
"""

#: Catalogues that give one key twice, each on a tree whose only problem is that
#: key. Each row: a name; the catalogue; the key's ``repr``, as the refusal names
#: it; and every spelling the catalogue gives the key in, from which the arm reads
#: the line of each occurrence.
DUPLICATES: list[tuple[str, str, str, tuple[str, ...]]] = [
    (
        "id-replaced",
        RAW_METADATA + _raw_entry(after_summary="    id: other\n"),
        "'id'",
        ("id: thing", "id: other"),
    ),
    (
        "id-same-value",
        RAW_METADATA + _raw_entry(after_id="    id: thing\n"),
        "'id'",
        ("id: thing",),
    ),
    (
        "id-quoted",
        RAW_METADATA + _raw_entry(after_id='    "id": other\n'),
        "'id'",
        ("id: thing", '"id": other'),
    ),
    (
        "id-trailing-space",
        RAW_METADATA + _raw_entry(after_id="    id : other\n"),
        "'id'",
        ("id: thing", "id : other"),
    ),
    (
        "metadata-owner",
        "owner: Owner\nreview: every six months\nowner: Owner\nnext_review: '2027-06-04'\n"
        + _raw_entry(),
        "'owner'",
        ("owner: Owner",),
    ),
    (
        "primitives-list",
        RAW_METADATA + "primitives:\n  - id: replaced\n" + _raw_entry(),
        "'primitives'",
        ("primitives:",),
    ),
    (
        "mapping-never-read",
        RAW_METADATA + "practices:\n  - id: BP-0152\n    id: BP-0105\n" + _raw_entry(),
        "'id'",
        ("id: BP-0152", "id: BP-0105"),
    ),
    (
        "flow-style",
        RAW_METADATA
        + (
            "primitives:\n"
            "  - {id: thing, group: runtime, name: Thing, summary: A thing., roots: [src/],"
            " code: [src/a.py], docs: [], adrs: [], id: other}\n"
        ),
        "'id'",
        ("id: thing", "id: other"),
    ),
    ("merge-value-only", CATALOGUE_MERGING_A_REPEAT, "'id'", ("id: thing", "id: other")),
    ("value-key", "= : a\n" + RAW_METADATA + _raw_entry() + "= : a\n", "'='", ("= : a",)),
    (
        "null-spellings",
        RAW_METADATA + "~: a\nnull: b\n" + _raw_entry(),
        "None",
        ("~: a", "null: b"),
    ),
    (
        "bool-spellings",
        RAW_METADATA + "yes: a\ntrue: b\n" + _raw_entry(),
        "True",
        ("yes: a", "true: b"),
    ),
    ("int-and-float", RAW_METADATA + "1: a\n1.0: b\n" + _raw_entry(), "1.0", ("1: a", "1.0: b")),
    (
        "key-with-a-line-break",
        CATALOGUE_WITH_A_REPEATED_BREAKING_KEY,
        repr("x\n" + ANNOTATION),
        (BREAKING_KEY,),
    ),
]


def _lines_giving(text: str, spellings: tuple[str, ...]) -> list[int]:
    """The numbers of the lines of ``text`` that give the key, in any of ``spellings``.

    The arm reads the line of each occurrence from the catalogue itself, so a line
    number in a refusal is held to the text and not to a second copy of it.
    """
    return sorted(
        number
        for spelling in spellings
        for number, line in enumerate(text.split("\n"), 1)
        if spelling in line
    )


@pytest.mark.parametrize(
    ("name", "text", "key", "spellings"),
    DUPLICATES,
    ids=[row[0] for row in DUPLICATES],
)
def test_a_key_one_mapping_gives_twice_is_refused_at_the_load(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    text: str,
    key: str,
    spellings: tuple[str, ...],
) -> None:
    """A red arm: at base the loader kept the later value, and ``main`` exited 0 with
    ``clean (1 entries, 1 map rows)``. An entry could say ``id`` again, and its
    identity was replaced with no refusal.

    The keys are compared as the loader builds them, never as the file spells them:
    ``id`` and ``"id"`` are one key, and so are ``id`` and ``id `` with a trailing
    space, ``~`` and ``null``, ``yes`` and ``true``, ``1`` and ``1.0``. Every mapping
    counts: an entry, the metadata, the list key, a mapping the checker never reads,
    a flow-style mapping and one that exists only as a merge value. The value key
    ``=`` counts as the key ``'='``. Every row holds the refusal to one printable
    line that names the key and the line of each occurrence, because the loader's
    mark carries line breaks of its own. ``key-with-a-line-break`` adds a key that
    holds a line break: no line of it can start a workflow command.
    """
    given = _lines_giving(text, spellings)
    assert len(given) == 2, given
    module = _plant(tmp_path, text)
    out, err = _run(module, capsys, 2)
    assert out == [], out
    assert len(err) == 1, err
    line = _line_starting(err, "primitives-catalogue: cannot parse ")
    assert f"duplicate key {key}" in line, line
    assert f"first given at line {given[0]}, column" in line, line
    # The mark is followed by the catalogue's own line, so the repeated occurrence's
    # line is read from the mark and not from the end of the text.
    assert re.findall(r", line (\d+), column \d+:\\n", line) == [str(given[1])], line


def _assert_clean(module: Any, capsys: pytest.CaptureFixture[str], entries: int = 1) -> None:
    """``main`` ends 0 with the clean line for ``entries`` entries, and nothing on stderr."""
    out, err = _run(module, capsys, 0)
    assert out == [f"primitives-catalogue: clean ({entries} entries, 1 map rows)"], out
    assert err == [], err


# --- The pins. Each passes on the checker before #739 too, and holds the refusal to
# --- the loader's own meaning: none is red evidence for the defect.

#: Two catalogues where ``id`` is one key of each of two mappings. Each row: a name,
#: the catalogue, and the number of entries its clean line names.
SAME_KEY_TWO_MAPPINGS: list[tuple[str, str, int]] = [
    (
        "two-entries",
        RAW_METADATA + _raw_entry() + "  - id: other\n" + RAW_ENTRY_BODY + RAW_ENTRY_PATHS,
        2,
    ),
    ("two-levels", RAW_METADATA + "practices:\n  - id: BP-0152\n" + _raw_entry(), 1),
]


@pytest.mark.parametrize(
    ("name", "text", "entries"),
    SAME_KEY_TWO_MAPPINGS,
    ids=[row[0] for row in SAME_KEY_TWO_MAPPINGS],
)
def test_the_same_key_in_two_mappings_is_not_a_repeat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str, text: str, entries: int
) -> None:
    """A pin, not a red arm: it passes on the checker before #739 too. It holds that a
    key belongs to one mapping and not to the document: two entries each say ``id``,
    and ``id`` sits at two nesting levels. It kills a scan over every key the
    document holds."""
    _assert_clean(_plant(tmp_path, text), capsys, entries)


#: An anchored mapping merged into the entry. The entry's own ``id`` rewrites the
#: merged one.
CATALOGUE_OVERRIDING_A_MERGED_KEY = """\
owner: Owner
review: every six months
next_review: '2027-06-04'
base: &b
  id: other
  group: runtime
  name: Thing
  summary: A thing.
  roots: [src/]
  code: [src/a.py]
  docs: []
  adrs: []
primitives:
  - <<: *b
    id: thing
"""


def test_a_key_a_merge_brings_in_that_the_mapping_rewrites_is_not_a_repeat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #739 too. It holds that a
    merged pair is not one of the mapping's own: the entry merges ``id: other`` and
    gives ``id: thing`` of its own, which is an override and not a repeat. It kills a
    scan placed after the merge, which reads both."""
    _assert_clean(_plant(tmp_path, CATALOGUE_OVERRIDING_A_MERGED_KEY), capsys)


def test_a_key_the_loader_cannot_hash_keeps_the_loader_s_own_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #739 too. It holds that a
    sequence used as a key ends in the loader's own line, ``found unhashable key``,
    and not in a traceback. The scan looks each key up in a ``dict``, which raises
    for a key it cannot hash, so it leaves that key to the loader. It kills a scan
    that refuses on any error a key raises."""
    module = _plant(tmp_path, "? [a, b]\n: c\n" + RAW_METADATA + _raw_entry())
    out, err = _run(module, capsys, 2)
    assert out == [], out
    assert len(err) == 1, err
    line = _line_starting(err, "primitives-catalogue: cannot parse ")
    assert "found unhashable key" in line, line


def test_the_value_key_given_once_is_not_a_repeat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #739 too. It holds that
    ``=`` is a key the loader accepts and builds as the text ``'='``. The base class
    re-tags it as a string before the scan builds it. It kills a scan placed before
    that, where the key's own tag names no constructor and the loader refuses it."""
    module = _plant(tmp_path, "= : a\n" + RAW_METADATA + _raw_entry())
    assert module.load_catalogue(module.CATALOGUE)["="] == "a"
    _assert_clean(module, capsys)


#: A merge source nested four levels deep. It merges ``k: 1`` and gives ``k: 2`` of
#: its own, and the entry that merges it sits above it in the document.
CATALOGUE_MERGING_A_DEEPER_SOURCE = """\
owner: Owner
review: every six months
next_review: '2027-06-04'
t: &t {k: 1}
a:
  x:
    y:
      s: &s
        <<: *t
        k: 2
primitives:
  - <<: *s
    id: thing
    group: runtime
    name: Thing
    summary: A thing.
    roots: [src/]
    code: [src/a.py]
    docs: []
    adrs: []
"""


def test_a_merge_source_nested_deeper_than_its_target_is_scanned_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #739 too. It holds that
    the scan runs once per mapping, at its first visit. The source ``s`` is
    flattened for the entry that merges it before it is constructed on its own, and
    by then its pairs hold the pair it merged. It kills a scan that runs at every
    flatten call, which reads ``s`` the second time with the merged pair in it."""
    _assert_clean(_plant(tmp_path, CATALOGUE_MERGING_A_DEEPER_SOURCE), capsys)


#: A catalogue whose entry carries text that reads like a second ``id``. The arm
#: writes its ``summary`` line, and that text, in place of ``@@SUMMARY@@``.
CATALOGUE_WITH_A_LOOK_ALIKE = (
    RAW_METADATA
    + "primitives:\n  - id: thing\n    group: runtime\n    name: Thing\n"
    + "@@SUMMARY@@"
    + RAW_ENTRY_PATHS
)

LOOK_ALIKES: list[tuple[str, str]] = [
    ("block-scalar", "    summary: |\n      id: other\n"),
    ("comment", "    summary: A thing.\n    # id: other\n"),
]


@pytest.mark.parametrize(("name", "look_alike"), LOOK_ALIKES, ids=[row[0] for row in LOOK_ALIKES])
def test_text_that_reads_like_a_repeated_key_is_not_a_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str, look_alike: str
) -> None:
    """A pin, not a red arm: it passes on the checker before #739 too. It holds that
    only keys count: a block scalar's text, and a comment, each hold the line that
    says ``id: other``, inside the entry whose ``id`` is ``thing``. The arm proves
    its input by reading the entry back through the loader: eight keys, ``id`` once.
    It kills a pre-scan of the raw text."""
    text = CATALOGUE_WITH_A_LOOK_ALIKE.replace("@@SUMMARY@@", look_alike)
    assert "id: other" in text
    module = _plant(tmp_path, text)
    entry = module.load_catalogue(module.CATALOGUE)["primitives"][0]
    assert list(entry) == ["id", "group", "name", "summary", "roots", "code", "docs", "adrs"]
    _assert_clean(module, capsys)


#: The entry merges two anchored mappings, each by its own ``<<``.
CATALOGUE_WITH_TWO_MERGE_KEYS = """\
owner: Owner
review: every six months
next_review: '2027-06-04'
identity: &identity
  id: thing
  group: runtime
text: &text
  name: Thing
  summary: A thing.
primitives:
  - <<: *identity
    <<: *text
    roots: [src/]
    code: [src/a.py]
    docs: []
    adrs: []
"""


def test_two_merge_keys_in_one_mapping_are_not_a_repeat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #739 too. It holds that
    ``<<`` is a merge key and not a key of the mapping. It kills a hook that builds
    every key node, under which the entry gives ``'<<'`` twice."""
    _assert_clean(_plant(tmp_path, CATALOGUE_WITH_TWO_MERGE_KEYS), capsys)


def test_two_keys_that_differ_in_case_are_not_a_repeat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #739 too. It holds that
    ``id`` and ``ID`` are two keys. It kills a comparison that folds the case of a
    key before it compares."""
    _assert_clean(
        _plant(tmp_path, RAW_METADATA + _raw_entry(after_summary="    ID: other\n")), capsys
    )


# --- A scalar its tag cannot fill (issue #741) --------------------------------
#
# The arms below hold the checker to one named refusal for a scalar whose standard tag its
# text cannot fill, as a value and as a key. PyYAML's constructors for ``!!int``, ``!!float``,
# ``!!bool`` and ``!!timestamp`` raise a plain ``ValueError``, ``IndexError``, ``KeyError`` or
# ``AttributeError`` for such a text, and none is a ``yaml.YAMLError``, so the handler around
# the load named none and the run ended as a traceback. Each red arm was run against the
# pre-fix checker (blob 3c8f67ad) to record its red. The pins pass on that checker too, and
# each docstring names itself as one: none is red evidence for the defect. The arms are the
# SDK checker's, in this module's shape: one load site, and a mark that the catalogue's own
# line follows.

#: The four standard tags whose constructor raises for a text the tag cannot hold, each as
#: the loader resolved it. That spelling is the same however the scalar was typed: ``!!int``
#: and ``!<tag:yaml.org,2002:int>`` resolve alike, and so does a plain scalar the resolver
#: types the same way.
INT = "tag:yaml.org,2002:int"
FLOAT = "tag:yaml.org,2002:float"
BOOL = "tag:yaml.org,2002:bool"
TIMESTAMP = "tag:yaml.org,2002:timestamp"


def _rewritten(text: str, old: str, new: str) -> str:
    """``text`` with its one occurrence of ``old`` replaced by ``new``."""
    assert text.count(old) == 1, old
    return text.replace(old, new)


#: The entry is a merge of an anchored mapping whose one value its tag cannot fill.
CATALOGUE_MERGING_AN_UNFILLABLE_VALUE = """\
owner: Owner
review: every six months
next_review: '2027-06-04'
t: &t
  x: !!int not-a-number
primitives:
  - <<: *t
    id: thing
    group: runtime
    name: Thing
    summary: A thing.
    roots: [src/]
    code: [src/a.py]
    docs: []
    adrs: []
"""

#: A catalogue with one scalar whose standard tag its text cannot fill, on a tree whose only
#: problem is that scalar. Each row: a name; the catalogue; the tag as the loader resolved
#: it; the scalar's text; and a spelling the catalogue gives where the node starts, from
#: which the arm reads that line: the tag's line where one is written, and the scalar's own
#: where none is.
UNFILLABLE_SCALARS: list[tuple[str, str, str, str, str]] = [
    (
        "int-text",
        RAW_METADATA + _raw_entry() + "x: !!int not-a-number\n",
        INT,
        "not-a-number",
        "!!int not-a-number",
    ),
    ("int-empty", RAW_METADATA + _raw_entry() + "x: !!int\n", INT, "", "x: !!int"),
    (
        "int-sign",
        RAW_METADATA + _raw_entry() + 'x: !!int "-"\n',
        INT,
        "-",
        "x: !!int",
    ),
    (
        "float-text",
        RAW_METADATA + _raw_entry() + "x: !!float not-a-number\n",
        FLOAT,
        "not-a-number",
        "!!float not-a-number",
    ),
    (
        "float-empty",
        RAW_METADATA + _raw_entry() + "x: !!float\n",
        FLOAT,
        "",
        "x: !!float",
    ),
    (
        "bool-text",
        RAW_METADATA + _raw_entry() + "x: !!bool maybe\n",
        BOOL,
        "maybe",
        "!!bool maybe",
    ),
    (
        "timestamp-text",
        RAW_METADATA + _raw_entry() + "x: !!timestamp not-a-date\n",
        TIMESTAMP,
        "not-a-date",
        "!!timestamp not-a-date",
    ),
    (
        "timestamp-range",
        RAW_METADATA + _raw_entry() + "x: !!timestamp 2026-13-01\n",
        TIMESTAMP,
        "2026-13-01",
        "!!timestamp 2026-13-01",
    ),
    (
        "plain-timestamp-range",
        RAW_METADATA + _raw_entry() + "x: 2026-13-01\n",
        TIMESTAMP,
        "2026-13-01",
        "x: 2026-13-01",
    ),
    (
        "key-int",
        RAW_METADATA + "!!int not-a-number: x\n" + _raw_entry(),
        INT,
        "not-a-number",
        "!!int not-a-number",
    ),
    ("key-int-empty", RAW_METADATA + "!!int : x\n" + _raw_entry(), INT, "", "!!int : x"),
    (
        "key-bool",
        RAW_METADATA + "!!bool maybe: x\n" + _raw_entry(),
        BOOL,
        "maybe",
        "!!bool maybe",
    ),
    (
        "key-timestamp",
        RAW_METADATA + "!!timestamp not-a-date: x\n" + _raw_entry(),
        TIMESTAMP,
        "not-a-date",
        "!!timestamp not-a-date",
    ),
    (
        "field",
        RAW_METADATA + _rewritten(_raw_entry(), "summary: A thing.", "summary: !!int not-a-number"),
        INT,
        "not-a-number",
        "summary: !!int not-a-number",
    ),
    (
        "metadata",
        _rewritten(RAW_METADATA, "owner: Owner", "owner: !!bool maybe") + _raw_entry(),
        BOOL,
        "maybe",
        "owner: !!bool maybe",
    ),
    (
        "list-item",
        RAW_METADATA + _raw_entry() + "x:\n  - 1\n  - !!int not-a-number\n",
        INT,
        "not-a-number",
        "!!int not-a-number",
    ),
    (
        "mapping-never-read",
        RAW_METADATA + "practices:\n  - id: BP-0152\n    why: !!int not-a-number\n" + _raw_entry(),
        INT,
        "not-a-number",
        "!!int not-a-number",
    ),
    (
        "merge-value-only",
        CATALOGUE_MERGING_AN_UNFILLABLE_VALUE,
        INT,
        "not-a-number",
        "!!int not-a-number",
    ),
    (
        "block-scalar",
        RAW_METADATA + _raw_entry() + "x: !!int |-\n      not-a-number\n",
        INT,
        "not-a-number",
        "x: !!int |-",
    ),
    (
        "verbatim-tag",
        RAW_METADATA + _raw_entry() + "x: !<tag:yaml.org,2002:int> not-a-number\n",
        INT,
        "not-a-number",
        "!<tag:yaml.org,2002:int>",
    ),
    (
        "key-after-value",
        RAW_METADATA + _raw_entry() + "x: !!int not-a-number\n!!bool maybe: y\n",
        BOOL,
        "maybe",
        "!!bool maybe: y",
    ),
    (
        "log-contract",
        RAW_METADATA + "!!bool " + BREAKING_KEY + ": 1\n" + _raw_entry(),
        BOOL,
        "x\n" + ANNOTATION,
        BREAKING_KEY,
    ),
]

#: A scalar whose text holds a character a log line cannot carry, written as the catalogue
#: writes it in a double-quoted scalar. The first row is ``log-contract`` again: the same
#: catalogue, held to the log contract on its own. The other two put the character in a
#: value under ``!!int``: a Unicode line separator, and a vertical tab.
BREAKING_SCALARS: list[tuple[str, str, str, str, str]] = [
    UNFILLABLE_SCALARS[-1],
    (
        "value-line-separator",
        RAW_METADATA + _raw_entry() + 'x: !!int "one\\u2028two"\n',
        INT,
        "one\u2028two",
        'x: !!int "one\\u2028two"',
    ),
    (
        "value-vertical-tab",
        RAW_METADATA + _raw_entry() + 'x: !!int "one\\vtwo"\n',
        INT,
        "one\x0btwo",
        'x: !!int "one\\vtwo"',
    ),
]


def _holds_an_unfillable_line(line: str, text: str, tag: str, scalar: str, spelling: str) -> None:
    """Hold one problem line to what the refusal of a scalar its tag cannot fill names.

    The line is held to its prefix, to the tag as the loader resolved it, to the scalar's
    text as its ``repr``, and to the line where the node starts, which is read from the
    catalogue itself and not from a second copy of it. The loader's mark is followed by the
    catalogue's own line, so the line number is read from the mark and not from the end of
    the text.
    """
    assert line.startswith("primitives-catalogue: cannot parse "), line
    assert f"found a scalar {scalar!r} that cannot fill its tag {tag}" in line, line
    given = _lines_giving(text, (spelling,))
    assert len(given) == 1, given
    assert re.findall(r", line (\d+), column \d+:\\n", line) == [str(given[0])], line


def _assert_refused_as_one_line(
    module: Any,
    capsys: pytest.CaptureFixture[str],
    text: str,
    tag: str,
    scalar: str,
    spelling: str,
) -> None:
    """``main`` exits 2 with the one problem line a scalar its tag cannot fill gets, and prints
    nothing on stdout."""
    out, err = _run(module, capsys, 2)
    assert out == [], out
    assert len(err) == 1, err
    _holds_an_unfillable_line(err[0], text, tag, scalar, spelling)


@pytest.mark.parametrize(
    ("name", "text", "tag", "scalar", "spelling"),
    UNFILLABLE_SCALARS,
    ids=[row[0] for row in UNFILLABLE_SCALARS],
)
def test_a_scalar_its_tag_cannot_fill_is_refused_at_the_load(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    text: str,
    tag: str,
    scalar: str,
    spelling: str,
) -> None:
    """A red arm: at base the constructor's own exception left the checker. Through ``main``
    in a test it raises out, and through the command the run ends as a traceback with exit 1,
    the code a finding returns. PyYAML's constructors for ``!!int``, ``!!float``, ``!!bool``
    and ``!!timestamp`` raise a plain ``ValueError``, ``IndexError``, ``KeyError`` or
    ``AttributeError`` for a text the tag cannot hold. None is a ``yaml.YAMLError``, so the
    handler around the load named none.

    Each tag is refused in the shapes a catalogue can give it: an unread field, an empty
    text, a quoted sign, a key, a key with an empty text, a field the checker reads, the
    metadata, an item of a list, a mapping the checker never reads, a mapping that exists
    only as a merge value, a block scalar, and the tag written out in full.
    ``plain-timestamp-range`` holds that the check sits on the tag and not on its spelling:
    no tag is written, and the resolver's own choice of ``timestamp`` for ``2026-13-01`` is
    refused like the written one. ``key-after-value`` holds the loader's order: the scan
    builds each mapping's keys before their values, so a badly tagged key on a LATER line is
    named over a badly tagged value on an earlier one, and the line is the key's."""
    _assert_refused_as_one_line(_plant(tmp_path, text), capsys, text, tag, scalar, spelling)


@pytest.mark.parametrize(
    ("name", "text", "tag", "scalar", "spelling"),
    BREAKING_SCALARS,
    ids=[row[0] for row in BREAKING_SCALARS],
)
def test_an_unfillable_scalar_holding_a_line_break_cannot_start_a_workflow_command(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    text: str,
    tag: str,
    scalar: str,
    spelling: str,
) -> None:
    """Holds the new refusal to the one-line rule at the print site. A red arm: at base the
    run ended as a traceback. The scalar's ``repr`` carries its line break as an escape, and
    the loader's mark carries a line break of its own. Both must reach the log as one
    printable line, and no line may start a workflow command. ``_run`` splits stderr on LF,
    CRLF and CR and holds every line to that; the arm adds that there is exactly one line."""
    _assert_refused_as_one_line(_plant(tmp_path, text), capsys, text, tag, scalar, spelling)


# --- The pins. Each passes on the checker before #741 too, and holds the check to the
# --- loader's own meaning: none is red evidence for the defect.

#: A text under each standard tag that the base constructor accepts, as the unread field
#: ``x:`` gives it. The four checked tags come first, each with a form a pattern of the
#: checker's own could refuse: the sexagesimal, the underscore, the text with spaces, the
#: overflow to infinity, and ``.nan``. Then the tags the check does not touch.
FILLING_TAGS = [
    "!!int 5",
    "!!int 0x1F",
    "!!int 1:2:3",
    "!!int -5",
    "!!int 1_000",
    '!!int " 12 "',
    "!!float 1.5",
    "!!float .inf",
    "!!float .nan",
    "!!float 1e999",
    "!!float 1:30.5",
    "!!bool TRUE",
    "!!bool off",
    "!!timestamp 2027-01-01",
    "!!timestamp 2001-12-14t21:59:43.10-05:00",
    "!!binary aGVsbG8=",
    "!!null anything",
    "!!str 5",
    "!!omap [a: 1, b: 2]",
    "!!pairs [a: 1, a: 2]",
    "!!set {a, b}",
    "!!seq [1, 2]",
    "!!map {a: 1}",
]


@pytest.mark.parametrize("tagged", FILLING_TAGS, ids=FILLING_TAGS)
def test_a_text_that_fills_its_explicit_tag_is_not_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tagged: str
) -> None:
    """A pin, not a red arm: it passes on the checker before #741 too. It holds that the
    base constructor alone decides whether a text fills its tag: the check calls it and
    refuses only when it raises. It kills a check that judges the text by a pattern of its
    own, which would refuse the sexagesimal, ``.nan``, the overflow and the text with spaces.
    The run exits 0 with the clean line and nothing on stderr."""
    _assert_clean(_plant(tmp_path, RAW_METADATA + _raw_entry() + f"x: {tagged}\n"), capsys)


def _catalogue_with(where: str, old: str, new: str) -> str:
    """The catalogue with ``new`` in place of ``old``, in the entry or in the metadata."""
    if where == "entry":
        return RAW_METADATA + _rewritten(_raw_entry(), old, new)
    return _rewritten(RAW_METADATA, old, new) + _raw_entry()


#: A field the checker reads, under a tag that fills it. Each row: a name; whether the field
#: is in the entry or in the metadata; the line the catalogue gives the field; the line with
#: the tag; and every line the run then prints on stderr, the count line left out. A tag that
#: builds a string gives no problem, ``!!null`` gives the missing line, and ``!!binary``
#: builds bytes.
TYPED_FIELDS: list[tuple[str, str, str, str, list[str]]] = [
    (
        "summary-int",
        "entry",
        "summary: A thing.",
        "summary: !!int 5",
        ["ERROR: entry thing: 'summary' must be a string, not int"],
    ),
    (
        "summary-float",
        "entry",
        "summary: A thing.",
        "summary: !!float 1.5",
        ["ERROR: entry thing: 'summary' must be a string, not float"],
    ),
    (
        "summary-bool",
        "entry",
        "summary: A thing.",
        "summary: !!bool yes",
        ["ERROR: entry thing: 'summary' must be a string, not bool"],
    ),
    (
        "summary-timestamp",
        "entry",
        "summary: A thing.",
        "summary: !!timestamp 2027-01-01",
        ["ERROR: entry thing: 'summary' must be a string, not date"],
    ),
    (
        "summary-binary",
        "entry",
        "summary: A thing.",
        "summary: !!binary aGVsbG8=",
        ["ERROR: entry thing: 'summary' must be a string, not bytes"],
    ),
    ("summary-str", "entry", "summary: A thing.", "summary: !!str x", []),
    (
        "summary-null",
        "entry",
        "summary: A thing.",
        "summary: !!null x",
        ["ERROR: entry thing: missing required field 'summary'"],
    ),
    (
        "id-int",
        "entry",
        "id: thing",
        "id: !!int 5",
        ["ERROR: entry #0: 'id' must be a string, not int"],
    ),
    (
        "next_review-timestamp",
        "metadata",
        "next_review: '2027-06-04'",
        "next_review: !!timestamp 2027-01-01",
        ["ERROR: top-level 'next_review' must be a string, not date"],
    ),
    (
        "owner-binary",
        "metadata",
        "owner: Owner",
        "owner: !!binary aGVsbG8=",
        ["ERROR: top-level 'owner' must be a string, not bytes"],
    ),
]


@pytest.mark.parametrize(
    ("name", "where", "old", "new", "lines"),
    TYPED_FIELDS,
    ids=[row[0] for row in TYPED_FIELDS],
)
def test_a_typed_field_under_a_tag_that_fills_keeps_the_typed_refusal(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    where: str,
    old: str,
    new: str,
    lines: list[str],
) -> None:
    """A pin, not a red arm: it passes on the checker before #741 too. It holds that the
    check returns what the base constructor returns and not a value of its own: a field the
    checker reads arrives as the int, the float, the bool, the date or the bytes the tag
    builds, and the typed refusal of #737 names it as it does without the tag, byte for byte.
    It kills a check that returns a value of its own for a tagged scalar: its text, or its
    value written as a string. A tag that builds a string gives the clean run."""
    module = _plant(tmp_path, _catalogue_with(where, old, new))
    if not lines:
        _assert_clean(module, capsys)
        return
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [*lines, f"primitives-catalogue: {len(lines)} finding(s)"], err


#: A key under each standard tag whose text the base constructor accepts, as an unread key
#: of the document gives it.
FILLING_KEYS = [
    "!!int 5",
    "!!float 1.5",
    "!!bool yes",
    "!!timestamp 2027-01-01",
    "!!binary aGVsbG8=",
    "!!str alpha",
    "!!null x",
]


@pytest.mark.parametrize("tagged", FILLING_KEYS, ids=FILLING_KEYS)
def test_a_key_whose_text_fills_its_explicit_tag_is_not_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tagged: str
) -> None:
    """A pin, not a red arm: it passes on the checker before #741 too. It holds that a key is
    refused for its text and never for carrying a tag: the scan builds each key through the
    same constructor as a value. It kills a check that refuses a key for carrying a tag, or
    for building anything but a string. The run exits 0 with the clean line."""
    _assert_clean(_plant(tmp_path, RAW_METADATA + f"{tagged}: x\n" + _raw_entry()), capsys)


def test_the_check_leaves_the_plain_loader_s_constructor_table_alone() -> None:
    """A pin, not a red arm: it passes on the checker before #741 too. It holds that the
    check is this checker's loader's alone. ``_load`` runs the checker's module, so the
    registration has run by the time the arm does.

    ``yaml.SafeLoader`` still holds ``SafeConstructor``'s own table, the four tags in it are
    still ``SafeConstructor``'s own functions, and ``yaml.safe_load`` still raises what it
    raised for a text that cannot fill a tag. It kills a registration on ``SafeConstructor``
    or on ``SafeLoader``, which changes every other YAML read in the process.

    PyYAML is reached through the loaded module, ``module.yaml``, which is the same package
    object an import gives. This module is under the strict typing gate and PyYAML ships no
    stubs, so an ``import yaml`` of its own would need a type ignore."""
    yaml = _load().yaml
    own = yaml.constructor.SafeConstructor.yaml_constructors
    assert yaml.SafeLoader.yaml_constructors is own
    for tag, name in ((INT, "int"), (FLOAT, "float"), (BOOL, "bool"), (TIMESTAMP, "timestamp")):
        built = getattr(yaml.constructor.SafeConstructor, f"construct_yaml_{name}")
        assert own[tag] is built, tag
    with pytest.raises(ValueError):
        yaml.safe_load("x: !!int not-a-number")
    with pytest.raises(KeyError):
        yaml.safe_load("x: !!bool maybe")
    with pytest.raises(AttributeError):
        yaml.safe_load("x: !!timestamp not-a-date")
    with pytest.raises(IndexError):
        yaml.safe_load("x: !!int")


#: A text the loader already refuses, each as the unread field ``x:`` gives it. ``!!binary``
#: refuses its own text; a tag the safe loader does not know is refused by name; and a
#: sequence or a mapping under one of the four tags is refused for its kind. The last two are
#: tags the loader meets as keys and names no constructor for.
LOADER_S_OWN = [
    '!!binary "not base64!"',
    '!!binary "caf\u00e9"',
    "!!binary aGVsbG8",
    "!foo bar",
    "!!int [1]",
    "!!int {a: 1}",
    "!!bool [1]",
    "!!timestamp {a: 1}",
    "!!omap foo",
    "!!set foo",
    "!!pairs foo",
    "!!seq foo",
    "!!map foo",
    "!!python/object:os.system",
    "!!merge foo",
    "!!value foo",
]


@pytest.mark.parametrize("tagged", LOADER_S_OWN, ids=LOADER_S_OWN)
def test_a_refusal_the_loader_already_makes_keeps_its_own_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tagged: str
) -> None:
    """A pin, not a red arm: it passes on the checker before #741 too. It holds that a refusal
    the loader already makes keeps its own text: the line the checker prints is the line the
    plain loader's own refusal gives on the same text, behind the checker's prefix and exit 2.
    It kills a check that catches ``yaml.YAMLError`` too, which would rewrite each of these
    lines, and one placed ahead of the constructor's own check of the node's kind."""
    module = _plant(tmp_path, RAW_METADATA + _raw_entry() + f"x: {tagged}\n")
    with pytest.raises(module.yaml.YAMLError) as plain:
        module.yaml.safe_load(module.CATALOGUE.read_text(encoding="utf-8"))
    out, err = _run(module, capsys, 2)
    assert out == [], out
    assert err == [
        "primitives-catalogue: "
        + module._one_line(f"cannot parse {module.CATALOGUE}: {plain.value}")
    ], err


def test_a_repeated_key_is_named_before_a_tag_that_cannot_fill(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #741 too. It holds that the scan
    for a repeated key runs before any value is built: ``y`` is given twice, and a key on the
    next line carries ``!!bool maybe``. The repeat is the one line, and it names the line of
    each occurrence. It kills a check that refuses while composing, ahead of the scan."""
    text = RAW_METADATA + "y: 1\ny: 2\n!!bool maybe: z\n" + _raw_entry()
    given = _lines_giving(text, ("y: 1", "y: 2"))
    assert len(given) == 2, given
    module = _plant(tmp_path, text)
    out, err = _run(module, capsys, 2)
    assert out == [], out
    assert len(err) == 1, err
    line = _line_starting(err, "primitives-catalogue: cannot parse ")
    assert "duplicate key 'y'" in line, line
    assert f"first given at line {given[0]}, column" in line, line
    assert re.findall(r", line (\d+), column \d+:\\n", line) == [str(given[1])], line
