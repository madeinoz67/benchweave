"""The primitives catalogue gate (BP-0152 rules 6 and 8).

``scripts/check_primitives_catalogue.py`` proves what a machine can prove
about ``docs/internal/primitives.yaml``: the file parses, every entry has the
required fields, ids are unique, every listed path exists and stays inside
the repository, and every ``docs/internal/architecture-map.md`` row has an
entry. Entries beyond the map are warnings, not findings.

Every arm but one is in-process against synthetic data. That one runs the real
checker over the committed catalogue, so a broken catalogue or a new
architecture-map row without an entry reds here before CI. Four of the #760 arms run
the real command in a process of its own, over a tree they plant and under a time
limit. The arms that follow it are hardening arms: #737 holds each problem to one
named line, #739 holds the checker to a refusal for a key one mapping gives twice,
#741 holds it to one named refusal for a scalar whose tag its text cannot fill, and
#760 holds it to a refusal for a path that leaves the repository root and for a
catalogue or a map that resolves outside it.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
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


def test_a_win32_style_truncation_refuses_a_listed_nul_path_before_the_filesystem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A red arm this platform can run: the POSIX pins cannot see a revert, because
    this interpreter raises instead of truncating. The Windows API cuts a path's
    text at the NUL, so ``resolve`` is patched here to do the same — the truncation
    is applied to the joined path a resolution would receive, not the listed text
    alone — and the arm holds the guard's answer to it: the refusal names the NUL
    path, and no resolve or exists call is made of a NUL-bearing path, which is
    the text-before-filesystem property the guard exists for. Red at base under
    the same patch (the base checker resolves the truncated path and reports the
    entry's path missing)."""
    original_resolve = Path.resolve

    def truncating_resolve(self: Path, *args: Any, **kwargs: Any) -> Path:
        text = str(self)
        cut = text.find("\x00")
        return original_resolve(Path(text[:cut] if cut != -1 else text), *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", truncating_resolve)
    module = _plant(tmp_path, _catalogue(code='["src/a.py", "a\\0b"]'))
    made = _record_calls(monkeypatch, ("resolve", "exists"))
    _out, err = _run(module, capsys, 1)
    line = _line_starting(err, "ERROR: entry thing: code: ")
    assert "cannot examine path a\\x00b" in line, line
    assert not [called for called in made if "\x00" in called], made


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


# --- Path containment (issue #760) ---------------------------------------------
#
# The arms below hold the checker to a refusal for a listed path that leaves the
# repository root: by its text, read under the rules of both platforms, and by
# where it resolves, with the root resolved the same way. The arms for the two
# files the checker reads follow them. Each red arm was run against the pre-fix
# checker (blob 5d27acaf) to record its red. Each docstring says whether the arm is
# red there or a pin, and names the interpreter where they differ.
#
# A tree stands at ``tmp_path/repo`` and ``tmp_path/outside`` is a directory beside
# it, so a link that leaves the repository points into the test's own temporary
# directory and an arm needs nothing from the host.


def _repo_and_outside(tmp_path: Path) -> tuple[Path, Path]:
    """``tmp_path/repo``, the tree an arm plants, and an empty ``tmp_path/outside``."""
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    outside.mkdir()
    return repo, outside


def _link(target: Path | str, name: Path, *, directory: bool = False) -> None:
    """A symbolic link at ``name`` that points at ``target``.

    Skips the arm only where Windows withheld the privilege to make one, its error
    1314: a user without the privilege, and a process outside Developer Mode. Any
    other failure is the arm's own and is left to fail.
    """
    try:
        os.symlink(target, name, target_is_directory=directory)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip(f"this process may not create a symbolic link: {exc}")
        raise


def _listed(*paths: str) -> str:
    """The paths as a YAML flow sequence of double-quoted scalars.

    A JSON string is a YAML double-quoted scalar: a backslash is written twice and a
    line break as ``\\n``, and the loader builds exactly the text the arm gives.
    """
    return "[" + ", ".join(json.dumps(path) for path in paths) + "]"


def _record_calls(monkeypatch: pytest.MonkeyPatch, names: tuple[str, ...]) -> list[str]:
    """The path of each call made of the ``Path`` methods in ``names`` after this returns.

    To resolve a path is to ask the filesystem about it. The checker must resolve a
    listed path that passes the text rule, and must not resolve one the rule refuses.
    The probes and the reads are what it must not make of a path it refuses.
    """
    made: list[str] = []

    def spied(original: Callable[..., Any]) -> Callable[..., Any]:
        def call(self: Path, *args: Any, **kwargs: Any) -> Any:
            made.append(str(self))
            return original(self, *args, **kwargs)

        return call

    for name in names:
        monkeypatch.setattr(Path, name, spied(getattr(Path, name)))
    return made


def _under(directory: Path, recorded: list[str]) -> set[Path]:
    """The recorded paths that sit under ``directory``.

    A record holds every call the process makes after it starts, and the harness
    makes its own. An arm's tree is its own, so the rest is set aside here.
    """
    return {Path(held) for held in recorded if Path(held).is_relative_to(directory)}


# --- A listed path whose text leaves a root on Windows. Every arm here is a red
# --- arm but the three pins the group closes with.

#: A listed path that leaves a root on Windows, each way it can be written: a
#: drive, with either separator and in either case; the drive-relative ``C:x``, which
#: has no separator after the colon, and a drive followed by a name with none; a UNC
#: path; the two device prefixes; a path rooted with one backslash and no drive; and
#: a ``..`` written with backslashes, at the start and after a directory. Under POSIX
#: each is an ordinary file name: none is absolute and none holds a POSIX ``..``.
LEAVES_ROOT_ON_WINDOWS = [
    r"C:\Windows\win.ini",
    "C:/Windows/win.ini",
    "c:/Windows/win.ini",
    r"C:Windows\win.ini",
    r"C:x",
    r"\\server\share\file",
    r"\\?\C:\Windows\win.ini",
    r"\\.\C:\x",
    r"\x",
    r"\Windows\win.ini",
    r"..\Windows\win.ini",
    r"src\..\..\Windows\win.ini",
]
LEAVES_ROOT_ON_WINDOWS_IDS = [
    "drive-backslash",
    "drive-forward-slash",
    "drive-lower-case",
    "drive-then-name",
    "drive-relative",
    "unc",
    "device-question",
    "device-dot",
    "rooted-backslash",
    "rooted-backslash-two-names",
    "dotdot-backslash",
    "dotdot-backslash-after-a-directory",
]


@pytest.mark.parametrize("listed", LEAVES_ROOT_ON_WINDOWS, ids=LEAVES_ROOT_ON_WINDOWS_IDS)
def test_a_path_that_leaves_a_root_on_windows_is_refused_as_escaping_on_every_platform(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], listed: str
) -> None:
    """A red arm. At base the text of a listed path was not read: the path was joined to
    the root and resolved under the host's rules alone. On a POSIX host each of these is
    an ordinary file name, so the checker looked for a file of that name under the root
    and reported the path as missing. On Windows the same path is outside the root, and
    the checker examined it on the host. On both, no line said that the path leaves the
    root.

    The arm plants nothing, so it asks the same on every host: the line is the escaping
    one and it is the only one. ``dotdot-backslash`` holds the rule to reading ``..`` as
    Windows writes it: ``os.path.relpath`` puts it between backslashes, and a rule that
    reads ``..`` only as a POSIX component lets that path reach the filesystem.
    """
    module = _plant(tmp_path, _catalogue(code=_listed("src/a.py", listed)))
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        f"ERROR: entry thing: code: path escapes the repository root: {listed}",
        "primitives-catalogue: 1 finding(s)",
    ], err


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a file name with a colon and backslashes does not exist on Windows",
)
@pytest.mark.parametrize(
    "listed",
    [r"C:\Windows\win.ini", r"\\server\share\file"],
    ids=[
        "drive",
        "unc",
    ],
)
def test_a_windows_absolute_path_is_refused_where_it_names_a_file_in_the_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], listed: str
) -> None:
    """A red arm, and the one that shows the defect on a POSIX host. The name is an
    ordinary file name there, so the tree can hold a file of that name. At base the
    checker found it and the run ended clean: a catalogue could carry a path that leaves
    the root on Windows, and the job that reads the catalogue runs on POSIX.

    The same path is a file outside the root on Windows, where the name cannot be a
    file. There the arm above this one holds it.
    """
    module = _plant(tmp_path, _catalogue(code=_listed("src/a.py", listed)))
    (tmp_path / listed).write_text("", encoding="utf-8")
    assert (tmp_path / listed).is_file()
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        f"ERROR: entry thing: code: path escapes the repository root: {listed}",
        "primitives-catalogue: 1 finding(s)",
    ], err


@pytest.mark.parametrize("listed", ["src/../src", r"src\..\src"], ids=["forward", "back"])
def test_a_dotdot_component_is_refused_wherever_it_sits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], listed: str
) -> None:
    """A red arm. At base ``src/../src`` resolved to the root's own ``src`` and the run
    was clean; ``src\\..\\src`` was a file name of one piece and was reported missing.
    The rule reads the text and asks no filesystem, so a ``..`` is refused between two
    directories on either platform, where the path it writes stays inside. It kills a
    rule that reads ``..`` only at the start of a path.
    """
    module = _plant(tmp_path, _catalogue(roots=_listed(listed), code="[src/a.py]"))
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        f"ERROR: entry thing: roots: path escapes the repository root: {listed}",
        "primitives-catalogue: 1 finding(s)",
    ], err


def test_a_relative_path_written_with_backslashes_is_not_refused_by_its_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #760 too. A backslash between
    two names leaves no root under either platform, so the rule does not refuse the path.

    What it is then depends on the host. On Windows it is ``src/a.py``, which the tree
    holds. On POSIX it is a file name of one piece, which the tree does not hold. It
    kills a rule that refuses a path for holding a backslash.
    """
    module = _plant(tmp_path, _catalogue(code=_listed("src/a.py", r"src\a.py")))
    if sys.platform == "win32":
        _assert_clean(module, capsys)
        return
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        r"ERROR: entry thing: code: missing path src\a.py",
        "primitives-catalogue: 1 finding(s)",
    ], err


def test_a_unc_path_written_with_forward_slashes_was_already_absolute(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #760 too. A UNC path written
    with forward slashes starts with a slash, so the base checker already refused it,
    resolved outside the root, with the same line. So the arms for the Windows rules are
    in backslashes: those are the spellings that reached the filesystem at base.
    """
    module = _plant(tmp_path, _catalogue(code=_listed("src/a.py", "//server/share/file")))
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        "ERROR: entry thing: code: path escapes the repository root: //server/share/file",
        "primitives-catalogue: 1 finding(s)",
    ], err


def test_a_posix_absolute_path_is_refused_by_its_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #760 too. An absolute path
    that names no drive was already refused at base, resolved outside the root, with the
    same line. It holds the POSIX reading of "absolute" to that line: the other absolute
    path the module lists (``//server/share/file``) names a UNC drive as well, so the
    Windows reading refuses that one alone. It kills a rule that drops both readings of a
    rooted path.
    """
    module = _plant(tmp_path, _catalogue(code=_listed("src/a.py", "/no/such/file")))
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        "ERROR: entry thing: code: path escapes the repository root: /no/such/file",
        "primitives-catalogue: 1 finding(s)",
    ], err


# --- A listed path that resolves outside the root. The base checker already refused
# --- it; each red arm here is red for its line, which did not say why.


@pytest.mark.parametrize("target", ["absolute", "relative"])
def test_a_listed_path_that_is_a_link_to_an_outside_file_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], target: str
) -> None:
    """The refusal is a pin: the base checker already refused a listed path by where it
    resolves. Red at base for the line alone, which did not say why, and the text of
    ``src/alias.py`` shows no reason.

    ``relative`` is the shape no reader of the catalogue sees: the link's target climbs
    with ``..``, and the listed path does not. The arm proves its input by resolving the
    link to the file outside the root before the run.
    """
    repo, outside = _repo_and_outside(tmp_path)
    module = _plant(repo, _catalogue(code=_listed("src/a.py", "src/alias.py")))
    file = outside / "a.py"
    file.touch()
    pointed = file if target == "absolute" else os.path.relpath(file, repo / "src")
    _link(pointed, repo / "src" / "alias.py")
    assert (repo / "src" / "alias.py").resolve() == file.resolve()
    assert not file.resolve().is_relative_to(repo.resolve())
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        "ERROR: entry thing: code: path escapes the repository root: src/alias.py: "
        "it resolves outside it",
        "primitives-catalogue: 1 finding(s)",
    ], err


def test_a_root_that_is_a_link_to_an_outside_directory_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal is a pin, red at base for the line alone, like the arm above. A root
    refused here is not examined as a directory afterwards, so the refusal is the only
    line.
    """
    repo, outside = _repo_and_outside(tmp_path)
    module = _plant(repo, _catalogue(roots='["src/", "src/linked-out/"]'))
    (outside / "demo").mkdir()
    _link(outside / "demo", repo / "src" / "linked-out", directory=True)
    assert (repo / "src" / "linked-out").resolve() == (outside / "demo").resolve()
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        "ERROR: entry thing: roots: path escapes the repository root: src/linked-out/: "
        "it resolves outside it",
        "primitives-catalogue: 1 finding(s)",
    ], err


def test_a_listed_path_under_a_directory_linked_outside_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal is a pin, red at base for the line alone, like the arms above. Neither
    listed path is a link: the directory on the way is. A check that asks only whether
    the listed path itself is a link passes both. Each listed path is named, in the
    order the entry lists them.
    """
    repo, outside = _repo_and_outside(tmp_path)
    module = _plant(repo)
    (repo / "src" / "a.py").unlink()
    (repo / "src").rmdir()
    (outside / "src").mkdir()
    (outside / "src" / "a.py").touch()
    _link(outside / "src", repo / "src", directory=True)
    assert (repo / "src").is_symlink()
    assert (repo / "src" / "a.py").resolve() == (outside / "src" / "a.py").resolve()
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        "ERROR: entry thing: roots: path escapes the repository root: src/: it resolves outside it",
        "ERROR: entry thing: code: path escapes the repository root: src/a.py: "
        "it resolves outside it",
        "primitives-catalogue: 2 finding(s)",
    ], err


def test_a_link_to_an_outside_target_that_does_not_exist_is_refused_as_escaping(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal is a pin, red at base for the line alone, like the arms above. A link
    whose target is missing points somewhere, and this one points out of the root. The
    line names that, and not only that nothing was there.
    """
    repo, outside = _repo_and_outside(tmp_path)
    module = _plant(repo, _catalogue(code=_listed("src/a.py", "src/dangling.py")))
    _link(outside / "not-there.py", repo / "src" / "dangling.py")
    assert not (outside / "not-there.py").exists()
    assert not (repo / "src" / "dangling.py").resolve().is_relative_to(repo.resolve())
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        "ERROR: entry thing: code: path escapes the repository root: src/dangling.py: "
        "it resolves outside it",
        "primitives-catalogue: 1 finding(s)",
    ], err


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a link name with a line break does not exist on Windows",
)
def test_a_path_that_resolves_outside_and_holds_a_line_break_cannot_start_a_workflow_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Red at base for the line alone, like the arms above; the one-line rule itself is a
    pin, and passes on the checker before #760 too. It holds the refusal for a path that
    resolves outside to the rule at the print site. The path is a link to a file outside
    the root, and its name holds a line break and then a workflow command.
    """
    repo, outside = _repo_and_outside(tmp_path)
    file = outside / "a.py"
    file.touch()
    listed = f"src/alias\n{ANNOTATION}.py"
    module = _plant(repo, _catalogue(code=_listed("src/a.py", listed)))
    _link(file, repo / listed)
    assert (repo / listed).resolve() == file.resolve()
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        "ERROR: entry thing: code: path escapes the repository root: src/alias\\n"
        + ANNOTATION
        + ".py: it resolves outside it",
        "primitives-catalogue: 1 finding(s)",
    ], err


@pytest.mark.parametrize("kind", ["link", "windows-form"])
def test_a_path_the_checker_refuses_is_never_probed_against_the_filesystem(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    """The arm records each call the checker makes of ``Path.resolve`` and of ``Path.exists``
    while it runs. The refused path is the subject of neither, no call sits outside the
    root, and the paths that pass are resolved and probed, which shows that the record
    holds the checker's own calls.

    ``link`` is a pin, not a red arm: the base checker refused a path by where it
    resolves and went on to the next. A link is resolved, because where it resolves is
    how it is caught, and ``exists()`` is not asked about it.

    ``windows-form`` is a red arm: at base the checker resolved the path and then asked
    ``exists()`` about it. On the POSIX host the name is harmless and the answer is
    False; on Windows the path is outside the root, and both calls are made there. The
    text rule refuses the path before the filesystem is asked about it at all. It kills
    a text rule that runs after the resolution or after the probe, and one that names the
    path and then asks the filesystem about it anyway.
    """
    repo, outside = _repo_and_outside(tmp_path)
    asked_of: tuple[str, ...]
    if kind == "link":
        listed, field = "src/linked-out/", "roots"
        asked_of = ("exists",)
    else:
        listed, field = r"C:\Windows\win.ini", "code"
        asked_of = ("resolve", "exists")
    paths = {"roots": '["src/", "src/linked-out/"]', "code": _listed("src/a.py", listed)}
    module = _plant(repo, _catalogue(**{field: paths[field]}))
    if kind == "link":
        (outside / "demo").mkdir()
        _link(outside / "demo", repo / "src" / "linked-out", directory=True)
    made = _record_calls(monkeypatch, asked_of)
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err[0].startswith(
        f"ERROR: entry thing: {field}: path escapes the repository root: {listed}"
    ), err
    assert err[1:] == ["primitives-catalogue: 1 finding(s)"], err
    asked = _under(tmp_path, made)
    assert not [call for call in asked if not call.is_relative_to(repo)], asked
    assert repo / listed not in asked, asked
    assert (repo / "src" / "a.py").resolve() in asked, asked


def test_each_listed_path_is_probed_under_the_resolved_root_and_not_through_a_link_to_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A red arm. At base the root was compared as it was given. The root here is a link
    to the tree, so every listed path resolved to the real tree, the root as given was
    not among its parents, and each was refused as escaping.

    After the fix the root is resolved with the path, and the probe is made under the
    resolved root. The link that was resolved is not on the way to the probe, so a link
    replaced after its resolution is not what the probe reads. It kills a probe of the
    path as listed, and a comparison of a resolved path with the root as it was given.
    """
    repo, _outside = _repo_and_outside(tmp_path)
    module = _plant(repo)
    alias = tmp_path / "alias-to-the-root"
    _link(repo, alias, directory=True)
    assert alias.is_symlink() and alias.resolve() == repo.resolve()
    module.ROOT = alias
    probes = _record_calls(monkeypatch, ("exists",))
    out, err = _run(module, capsys, 0)
    assert out == ["primitives-catalogue: clean (1 entries, 1 map rows)"], out
    assert err == [], err
    asked = _under(tmp_path, probes)
    assert asked == {(repo / "src").resolve(), (repo / "src" / "a.py").resolve()}, asked
    assert not [probe for probe in asked if probe.is_relative_to(alias)], asked


def test_a_root_that_cannot_be_resolved_is_named_once_and_no_listed_path_is_judged(
    tmp_path: Path,
) -> None:
    """Red at base for the line alone; the refusal is a pin, and passes on the checker
    before #760 too. ``Path.resolve()`` raises ``ValueError`` for a path holding a NUL,
    which is not an ``OSError``. The base checker refused each listed path with the
    root's reason: two lines that were the root's and not the paths'. One line names the
    root now, and no listed path is named with a reason that is not its own. It kills a
    resolution of the root that lets the exception leave the checker, and one that
    judges a listed path under such a root.

    Such a root reaches ``check_catalogue`` from a caller: the command's own root is
    resolved when the module is loaded.
    """
    module = _plant(tmp_path)
    errors, warnings = module.check_catalogue(_data([_entry()]), Path("a\x00b"), ["Thing"])
    assert warnings == []
    assert len(errors) == 1, errors
    assert errors[0].startswith("cannot resolve the repository root: "), errors[0]
    assert "null" in errors[0], errors[0]


# --- The pins. Each passes on the checker before #760 too, and holds the rule to the
# --- paths that stay inside: none is red evidence for the defect.


def test_a_link_whose_target_is_inside_the_repository_still_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #760 too. It holds that a
    path is judged by where it resolves and not by whether a link is on the way: a file
    through a relative link, a path under a linked directory, and that directory as a
    root. The directory link's target climbs with ``..`` and stays inside. It kills a
    check that refuses every symbolic link, and one that reads ``..`` in a link's target
    as an escape.
    """
    repo, _outside = _repo_and_outside(tmp_path)
    module = _plant(
        repo,
        _catalogue(
            roots='["src/", "src/linked/"]',
            code='["src/a.py", "src/linked/b.py"]',
            docs='["docs/alias.md"]',
        ),
    )
    (repo / "lib").mkdir()
    (repo / "lib" / "b.py").write_text("", encoding="utf-8")
    _link("../lib", repo / "src" / "linked", directory=True)
    (repo / "docs" / "note.md").write_text("", encoding="utf-8")
    _link("note.md", repo / "docs" / "alias.md")
    assert (repo / "src" / "linked" / "b.py").resolve() == (repo / "lib" / "b.py").resolve()
    assert (repo / "docs" / "alias.md").resolve() == (repo / "docs" / "note.md").resolve()
    _assert_clean(module, capsys)


def test_a_dangling_link_whose_target_is_inside_the_repository_is_missing_not_escaping(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #760 too. It holds that the
    line for a link is decided by where the link points. This one points inside the
    root, at a file that is not there, and it is named as missing. It kills a check that
    names every dangling link as escaping.
    """
    repo, _outside = _repo_and_outside(tmp_path)
    module = _plant(repo, _catalogue(docs='["docs/alias.md"]'))
    _link("not-there.md", repo / "docs" / "alias.md")
    assert (repo / "docs" / "alias.md").resolve() == (repo / "docs" / "not-there.md").resolve()
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        "ERROR: entry thing: docs: missing path docs/alias.md",
        "primitives-catalogue: 1 finding(s)",
    ], err


# --- The two files the checker reads: the catalogue and the architecture map. The
# --- second half of #760. Each is resolved, refused when it resolves outside the
# --- repository, and read at the path it resolved to.


def _link_outside(path: Path, outside: Path) -> Path:
    """Move ``path`` to ``outside``, keep its name, and leave a link at ``path``.

    Returns the file the link leads to. An arm proves its input with it: that file,
    and the one ``path`` resolves to.
    """
    target = outside / path.name
    path.rename(target)
    _link(target, path)
    return target


#: A map that sits outside the repository. Its one row names a subsystem that no
#: catalogue entry has, so a run that prints that row read the file.
OUTSIDE_MAP_TEXT = (
    "| Subsystem | Packages | What it owns |\n|---|---|---|\n"
    "| FromOutside | `src/` | a row that no entry names |\n"
)


@pytest.mark.parametrize("linked", ["file", "parent-directory"])
def test_a_catalogue_that_resolves_outside_the_repository_is_refused_unread(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], linked: str
) -> None:
    """A red arm: at base the loader opened the target, and the run ended clean on a
    catalogue that is not in the repository.

    ``parent-directory`` is the shape where the catalogue file itself is no link: the
    directory above it is. A contribution that adds that link writes the catalogue
    through it.
    """
    repo, outside = _repo_and_outside(tmp_path)
    module = _plant(repo)
    if linked == "file":
        target = _link_outside(module.CATALOGUE, outside)
    else:
        internal = module.CATALOGUE.parent
        internal.rename(outside / internal.name)
        _link(outside / internal.name, internal, directory=True)
        target = outside / internal.name / module.CATALOGUE.name
    assert module.CATALOGUE.resolve() == target.resolve()
    assert not target.resolve().is_relative_to(repo.resolve())
    assert module.CATALOGUE.read_text(encoding="utf-8") == CATALOGUE_TEXT
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        f"ERROR: cannot read {module.CATALOGUE}: it resolves outside the repository root",
        "primitives-catalogue: 1 finding(s)",
    ], err


def test_a_map_that_is_a_link_to_an_outside_file_is_refused_unread(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A red arm: at base the map was read through the path as given, so the row of a
    file outside the repository reached the lines. The catalogue is a trust surface,
    because an entry can point an agent outside the checkout, and the map has the same
    property.
    """
    repo, outside = _repo_and_outside(tmp_path)
    module = _plant(repo)
    target = outside / module.ARCHITECTURE_MAP.name
    target.write_text(OUTSIDE_MAP_TEXT, encoding="utf-8")
    module.ARCHITECTURE_MAP.unlink()
    _link(target, module.ARCHITECTURE_MAP)
    assert module.ARCHITECTURE_MAP.read_text(encoding="utf-8") == OUTSIDE_MAP_TEXT
    assert not target.resolve().is_relative_to(repo.resolve())
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        f"ERROR: cannot read {module.ARCHITECTURE_MAP}: it resolves outside the repository root",
        "primitives-catalogue: 1 finding(s)",
    ], err


@pytest.mark.parametrize("read_name", ["catalogue", "map"])
def test_a_containment_refusal_is_a_catalogue_error_that_exits_as_a_finding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], read_name: str
) -> None:
    """A red arm: at base neither read was refused, so nothing was raised.

    The refusal is a ``CatalogueError``, so a caller that names that type meets it. It
    is a class of its own, so ``main`` can give it the exit code of a finding and keep
    the indeterminate exit for a file that cannot be read or parsed. That is the exit
    code the SDK's checker gives a refusal, and the one this checker gives a listed
    path that escapes: an escape is a defect in what was committed, where a file that
    cannot be read is not. It kills a ``main`` that gives the refusal the indeterminate
    exit, and a refusal raised as the plain type.
    """
    repo, outside = _repo_and_outside(tmp_path)
    module = _plant(repo)
    if read_name == "catalogue":
        path = module.CATALOGUE
        _link_outside(path, outside)
    else:
        path = module.ARCHITECTURE_MAP
        moved = outside / path.name
        moved.write_text(OUTSIDE_MAP_TEXT, encoding="utf-8")
        path.unlink()
        _link(moved, path)
    assert not path.resolve().is_relative_to(repo.resolve())
    read = module.load_catalogue if read_name == "catalogue" else module.map_subsystems
    with pytest.raises(module.CatalogueError) as held:
        read()
    assert type(held.value) is not module.CatalogueError
    out, err = _run(module, capsys, 1)
    assert out == [], out
    assert err == [
        f"ERROR: cannot read {path}: it resolves outside the repository root",
        "primitives-catalogue: 1 finding(s)",
    ], err


@pytest.mark.skipif(sys.platform == "win32", reason="os.mkfifo does not exist on Windows")
@pytest.mark.parametrize(
    "where",
    ["listed-link-outside", "catalogue-link-outside", "map-link-outside", "listed-inside"],
)
def test_the_checker_opens_no_file_for_content_even_where_a_link_resolves(
    tmp_path: Path, where: str
) -> None:
    """Holds that the checker reads no listed file, and that it refuses the catalogue and
    the map before it opens either.

    A FIFO with no writer blocks a process that opens it for reading and never lets it
    go. One is put everywhere the checker could read from: at the target of a listed
    link that leaves the root, at the target of the catalogue, at the target of the map,
    and on a listed path of its own. The real command runs in a process of its own and
    under a time limit, so a checker that opens one fails the arm instead of hanging the
    suite.

    ``listed-inside`` is a pin, not a red arm: ``exists()`` answers for a FIFO without
    opening it, at base and here. ``listed-link-outside`` is a pin on the read, red at
    base for the line alone. The other two are red arms: at base the command opened the
    FIFO and did not return.
    """
    repo, outside = _repo_and_outside(tmp_path)
    fifo = outside / "pipe"
    os.mkfifo(fifo)
    (repo / "scripts").mkdir(parents=True)
    command = repo / "scripts" / SCRIPT.name
    shutil.copyfile(SCRIPT, command)
    root = repo.resolve()
    if where == "listed-link-outside":
        _plant(repo, _catalogue(code=_listed("src/a.py", "src/pipe-link")))
        _link(fifo, repo / "src" / "pipe-link")
        code, line, exact = (
            1,
            "ERROR: entry thing: code: path escapes the repository root: src/pipe-link",
            False,
        )
    elif where == "catalogue-link-outside":
        module = _plant(repo)
        module.CATALOGUE.unlink()
        _link(fifo, module.CATALOGUE)
        code, line, exact = (
            1,
            f"ERROR: cannot read {root / 'docs/internal/primitives.yaml'}: "
            "it resolves outside the repository root",
            True,
        )
    elif where == "map-link-outside":
        module = _plant(repo)
        module.ARCHITECTURE_MAP.unlink()
        _link(fifo, module.ARCHITECTURE_MAP)
        code, line, exact = (
            1,
            f"ERROR: cannot read {root / 'docs/internal/architecture-map.md'}: "
            "it resolves outside the repository root",
            True,
        )
    else:
        _plant(repo, _catalogue(code=_listed("src/a.py", "src/inside-pipe")))
        os.mkfifo(repo / "src" / "inside-pipe")
        code, line, exact = 0, "primitives-catalogue: clean (1 entries, 1 map rows)", True
    run = subprocess.run(
        [sys.executable, str(command)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert run.returncode == code, run.stderr
    if code == 0:
        assert run.stdout == line + "\n", run.stdout
        assert run.stderr == "", run.stderr
        return
    assert run.stdout == "", run.stdout
    held = run.stderr.splitlines()
    assert len(held) == 2, held
    assert (held[0] == line) if exact else held[0].startswith(line), held
    assert held[1] == "primitives-catalogue: 1 finding(s)", held


def test_each_file_the_checker_reads_is_opened_under_the_resolved_root_and_not_through_a_link_to_it(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A red arm. At base the catalogue was opened, and the map read, through the root as
    it was given. The root here is a link to the tree, so both reads went through the
    link.

    Containment is established on the resolved path, and each file is then read at that
    path. The link that was resolved is not on the way to the read, so a link replaced
    after its resolution is not what the checker reads. It kills a read of either file
    through the path as given.
    """
    repo, _outside = _repo_and_outside(tmp_path)
    module = _plant(repo)
    alias = tmp_path / "alias-to-the-root"
    _link(repo, alias, directory=True)
    module.ROOT = alias
    module.CATALOGUE = alias / "docs" / "internal" / "primitives.yaml"
    module.ARCHITECTURE_MAP = alias / "docs" / "internal" / "architecture-map.md"
    made = _record_calls(monkeypatch, ("read_text",))
    out, err = _run(module, capsys, 0)
    assert out == ["primitives-catalogue: clean (1 entries, 1 map rows)"], out
    assert err == [], err
    opened = _under(tmp_path, made)
    assert opened == {
        repo.resolve() / "docs" / "internal" / "primitives.yaml",
        repo.resolve() / "docs" / "internal" / "architecture-map.md",
    }, opened


def test_a_root_that_cannot_be_resolved_refuses_the_read_as_one_that_cannot_be_made(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A red arm: at base the root played no part in a read, so the run was clean under a
    root that can contain nothing. ``Path.resolve()`` raises ``ValueError`` for the root,
    which is not an ``OSError``.

    The refusal is a plain cannot-read and not a containment one: no path was found to
    leave the root, and the run cannot say whether it would. So the run exits 2 with
    one named line. It kills a resolution of the root that lets the exception leave the
    checker, and one that reports the refusal as an escape.

    Such a root reaches the checker from a caller: the command's own root is resolved
    when the module is loaded.
    """
    module = _plant(tmp_path)
    module.ROOT = Path("a\x00b")
    with pytest.raises(module.CatalogueError) as held:
        module.map_subsystems()
    assert type(held.value) is module.CatalogueError
    out, err = _run(module, capsys, 2)
    assert out == [], out
    assert len(err) == 1, err
    assert err[0].startswith(f"primitives-catalogue: cannot read {module.CATALOGUE}: "), err[0]
    assert "null" in err[0], err[0]


# --- The pins. Each passes on the checker before #760 too, and holds the two reads to
# --- the rule of a listed path, which is where a file resolves, and to the two files
# --- the checker reads by default.


def test_a_path_a_caller_gives_is_read_as_it_is_given_wherever_it_sits(tmp_path: Path) -> None:
    """A pin, not a red arm: it passes on the checker before #760 too. The containment
    refusal guards the two files the checker reads by default, which are the two a
    contribution can replace with a link. No catalogue value reaches a ``path`` a caller
    gives, so that path is the caller's own location: it is read as it is given, and not
    refused for sitting outside the root.

    It kills a containment on an explicit path. The arm of #739 that loads an unparseable
    catalogue by an explicit path cannot tell the two apart, because a containment refusal
    is a ``CatalogueError`` too.
    """
    repo, outside = _repo_and_outside(tmp_path)
    module = _plant(repo)
    catalogue = outside / "given.yaml"
    catalogue.write_text(CATALOGUE_TEXT, encoding="utf-8")
    given_map = outside / "given-map.md"
    given_map.write_text(MAP_TEXT, encoding="utf-8")
    assert not catalogue.resolve().is_relative_to(repo.resolve())
    assert not given_map.resolve().is_relative_to(repo.resolve())
    assert module.load_catalogue(catalogue)["primitives"][0]["id"] == "thing"
    assert module.map_subsystems(given_map) == ["Thing"]


def test_a_catalogue_that_is_a_link_to_a_file_inside_the_repository_is_still_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #760 too. It holds the
    catalogue to the rule of a listed path, which is where the file resolves: judged by
    that and not by whether a link is on the way. It kills a check that refuses the
    catalogue for being a link.
    """
    repo, _outside = _repo_and_outside(tmp_path)
    module = _plant(repo)
    moved = repo / "docs" / "primitives.yaml"
    module.CATALOGUE.rename(moved)
    _link("../primitives.yaml", module.CATALOGUE)
    assert module.CATALOGUE.is_symlink()
    assert module.CATALOGUE.resolve() == moved.resolve()
    _assert_clean(module, capsys)


def test_a_map_that_is_a_link_to_a_file_inside_the_repository_is_still_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin, not a red arm: it passes on the checker before #760 too. It holds the map to
    the same rule. The file the link points at names a subsystem the catalogue has no
    entry for, so the lines show that the file was read. It kills a check that refuses the
    map for being a link.
    """
    repo, _outside = _repo_and_outside(tmp_path)
    module = _plant(repo)
    module.ARCHITECTURE_MAP.write_text(MAP_TEXT.replace("| Thing |", "| Other |"), encoding="utf-8")
    moved = repo / "docs" / "map.md"
    module.ARCHITECTURE_MAP.rename(moved)
    _link("../map.md", module.ARCHITECTURE_MAP)
    assert module.ARCHITECTURE_MAP.is_symlink()
    assert module.ARCHITECTURE_MAP.resolve() == moved.resolve()
    out, err = _run(module, capsys, 1)
    assert out == ["WARN: catalogue entry 'Thing' has no architecture-map row"], out
    assert err == [
        "ERROR: architecture-map row 'Other' has no catalogue entry",
        "primitives-catalogue: 1 finding(s)",
    ], err
