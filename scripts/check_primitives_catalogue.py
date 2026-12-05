"""CI gate: the primitives catalogue (BP-0152 rule 6, with rule 7's map sync).

``docs/internal/primitives.yaml`` is the gateway's one catalogue of building
blocks (BP-0152 rule 1). This check proves the parts a machine can prove:

- the file parses and carries an owner and a review date;
- every entry has an id, group, name, summary and at least one root;
- every value the checker compares or formats is a string: an entry's ``id``,
  ``group``, ``name`` and ``summary``, and the catalogue's ``owner`` and
  ``next_review``. A value YAML parsed as anything else — a number, a bool, an
  unquoted date, a mapping or a list — is refused by field name;
- ids are unique;
- every path in ``roots``, ``code``, ``docs`` and ``adrs`` exists and resolves
  inside the repository;
- every row of ``docs/internal/architecture-map.md`` has an entry.

An entry with no architecture-map row is a WARNING, not a finding: a newly
added primitive should gain its map row in the same change, and the warning
keeps the pair from drifting silently while it does not.

Every problem prints as one line. A value a problem line interpolates can hold
a line break or a control character; each is written as an escape at the print
site, so no value can split a line or start a GitHub Actions workflow command.

What it does NOT prove (the catalogue states the same limits): that an entry
still describes the code it points at, or that a listed decision record is
still current — ``.claude/deep-review/`` carries no supersession marker. On
Python 3.14 and later a ``Path`` probe answers False instead of raising for a
path the filesystem will not examine, so a listed path under such a directory
is named as a missing path and the run does not stop at it; Python 3.13 and
earlier print the filesystem's reason.

Exit codes (the contract the CI job and the unit tests pin):

- 0 — clean.
- 1 — findings: a malformed or mistyped entry, a duplicate id, a missing or
  escaping path, a listed path the filesystem will not examine, or an
  architecture-map row with no entry.
- 2 — INDETERMINATE (fail closed): the catalogue or the map is missing,
  cannot be read as UTF-8, or the catalogue does not parse or is nested past
  the loader's limit.

Run locally: ``uv run python scripts/check_primitives_catalogue.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[1]
CATALOGUE = ROOT / "docs" / "internal" / "primitives.yaml"
ARCHITECTURE_MAP = ROOT / "docs" / "internal" / "architecture-map.md"

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_INDETERMINATE = 2

SCALAR_FIELDS = ("id", "group", "name", "summary")
OPTIONAL_PATH_FIELDS = ("code", "docs", "adrs")
METADATA_FIELDS = ("owner", "next_review")


class CatalogueError(Exception):
    """The catalogue or the architecture map could not be read."""


def _cannot_read(target: Path, exc: OSError | UnicodeDecodeError) -> CatalogueError:
    """The refusal for a file the loader cannot read as UTF-8 text."""
    if isinstance(exc, UnicodeDecodeError):
        return CatalogueError(f"cannot read {target}: not UTF-8 text: {exc}")
    return CatalogueError(f"cannot read {target}: {exc.strerror or exc}")


def load_catalogue(path: Path | None = None) -> Any:
    """Parse the catalogue. ``None`` resolves the module default at call time."""
    target = CATALOGUE if path is None else path
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise _cannot_read(target, exc) from exc
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CatalogueError(f"cannot parse {target}: {exc}") from exc
    except RecursionError as exc:
        raise CatalogueError(f"cannot parse {target}: nested too deeply to load: {exc}") from exc


def map_subsystems(path: Path | None = None) -> list[str]:
    """The subsystem names in the architecture map's first table."""
    target = ARCHITECTURE_MAP if path is None else path
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise _cannot_read(target, exc) from exc
    names: list[str] = []
    in_table = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("|"):
            in_table = True
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            first = cells[0] if cells else ""
            if not first or first.casefold() == "subsystem":
                continue
            if set(first) <= {"-", ":", " "}:
                continue
            names.append(first)
        elif in_table:
            break
    if not names:
        raise CatalogueError(f"no table rows found in {target}")
    return names


def _normalise(value: str) -> str:
    return " ".join(value.split()).casefold()


def _missing(value: Any) -> bool:
    """True when a required field holds nothing.

    A non-string that is falsy (``0``, ``false``) is not missing: it is present
    and mistyped, and the caller names it as such.
    """
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple)):
        return not value
    return False


def _yaml_kind(value: Any) -> str:
    """The kind a problem line names for a value that is not a string."""
    if isinstance(value, dict):
        return "a mapping"
    if isinstance(value, list):
        return "a list"
    return type(value).__name__


def _resolve(root: Path, rel: str) -> tuple[Path | None, str | None]:
    try:
        candidate = (root / rel).resolve()
    except OSError as exc:
        return None, f"cannot examine path {rel}: {exc.strerror or exc}"
    except ValueError as exc:
        # A listed path holding a NUL raises ValueError, which is not an
        # OSError. The exception's own text carries no path here.
        return None, f"cannot examine path {rel}: {exc}"
    if candidate != root and root not in candidate.parents:
        return None, f"path escapes the repository root: {rel}"
    return candidate, None


def _check_paths(errors: list[str], root: Path, label: str, field: str, values: list[Any]) -> None:
    for rel in values:
        if not isinstance(rel, str):
            errors.append(f"entry {label}: {field}: non-string path {rel!r}")
            continue
        resolved, problem = _resolve(root, rel)
        if problem is not None:
            errors.append(f"entry {label}: {field}: {problem}")
            continue
        if resolved is None:
            continue
        try:
            present = resolved.exists()
        except OSError as exc:
            errors.append(
                f"entry {label}: {field}: cannot examine path {rel}: {exc.strerror or exc}"
            )
            continue
        if not present:
            errors.append(f"entry {label}: {field}: missing path {rel}")


def check_catalogue(data: Any, root: Path, map_names: list[str]) -> tuple[list[str], list[str]]:
    """Return ``(errors, warnings)`` for a parsed catalogue."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(data, dict):
        return ["the catalogue is not a mapping"], warnings
    for field in METADATA_FIELDS:
        value = data.get(field)
        if _missing(value):
            errors.append(f"missing top-level {field!r}")
        elif not isinstance(value, str):
            errors.append(f"top-level {field!r} must be a string, not {_yaml_kind(value)}")
    entries = data.get("primitives")
    if not isinstance(entries, list) or not entries:
        errors.append("missing or empty 'primitives' list")
        return errors, warnings

    seen: set[str] = set()
    entry_names: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            errors.append(f"entry #{index}: not a mapping")
            continue
        identifier = entry.get("id")
        label = identifier if isinstance(identifier, str) and identifier else f"#{index}"
        for field in SCALAR_FIELDS:
            value = entry.get(field)
            if _missing(value):
                errors.append(f"entry {label}: missing required field {field!r}")
            elif not isinstance(value, str):
                errors.append(f"entry {label}: {field!r} must be a string, not {_yaml_kind(value)}")
        if isinstance(identifier, str) and identifier:
            if identifier in seen:
                errors.append(f"duplicate id {identifier!r}")
            seen.add(identifier)
        name = entry.get("name")
        if isinstance(name, str) and name:
            entry_names.add(_normalise(name))
        roots = entry.get("roots")
        if roots is None or (isinstance(roots, str) and not roots.strip()):
            errors.append(f"entry {label}: missing required field 'roots'")
        elif not isinstance(roots, list) or not roots:
            errors.append(f"entry {label}: 'roots' must be a non-empty list")
        else:
            _check_paths(errors, root, label, "roots", roots)
        for field in OPTIONAL_PATH_FIELDS:
            values = entry.get(field)
            if values is None:
                continue
            if not isinstance(values, list):
                errors.append(f"entry {label}: {field!r} must be a list")
                continue
            _check_paths(errors, root, label, field, values)

    map_normalised = {_normalise(name): name for name in map_names}
    for key, name in map_normalised.items():
        if key not in entry_names:
            errors.append(f"architecture-map row {name!r} has no catalogue entry")
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if isinstance(name, str) and name and _normalise(name) not in map_normalised:
            warnings.append(f"catalogue entry {name!r} has no architecture-map row")
    return errors, warnings


def _one_line(text: str) -> str:
    """``text`` with every character that cannot sit in a log line escaped.

    A problem line interpolates catalogue values, and a value can hold a line
    break or a control character. Printed raw, the value could start a log line,
    and on a GitHub Actions runner a line that starts with ``::`` is a workflow
    command. ``str.isprintable()`` decides what cannot sit in a line: it rejects
    the controls, the Unicode line separators and the format characters.
    """
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in text
    )


def main(argv: list[str] | None = None) -> int:
    del argv  # no arguments; kept so the test can call main in-process
    try:
        data = load_catalogue()
        map_names = map_subsystems()
    except CatalogueError as exc:
        print(f"primitives-catalogue: {_one_line(str(exc))}", file=sys.stderr)
        return EXIT_INDETERMINATE
    errors, warnings = check_catalogue(data, ROOT, map_names)
    for warning in warnings:
        print(f"WARN: {_one_line(warning)}")
    for error in errors:
        print(f"ERROR: {_one_line(error)}", file=sys.stderr)
    if errors:
        print(f"primitives-catalogue: {len(errors)} finding(s)", file=sys.stderr)
        return EXIT_FINDINGS
    entry_count = len(data["primitives"]) if isinstance(data, dict) else 0
    print(f"primitives-catalogue: clean ({entry_count} entries, {len(map_names)} map rows)")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
