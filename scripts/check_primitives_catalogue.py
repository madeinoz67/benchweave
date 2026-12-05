"""CI gate: the primitives catalogue (BP-0152 rule 6, with rule 7's map sync).

``docs/internal/primitives.yaml`` is the gateway's one catalogue of building
blocks (BP-0152 rule 1). This check proves the parts a machine can prove:

- the file parses and carries an owner and a review date;
- every entry has an id, group, name, summary and at least one root;
- ids are unique;
- every path in ``roots``, ``code``, ``docs`` and ``adrs`` exists and resolves
  inside the repository;
- every row of ``docs/internal/architecture-map.md`` has an entry.

An entry with no architecture-map row is a WARNING, not a finding: a newly
added primitive should gain its map row in the same change, and the warning
keeps the pair from drifting silently while it does not.

What it does NOT prove (the catalogue states the same limits): that an entry
still describes the code it points at, or that a listed decision record is
still current — ``.claude/deep-review/`` carries no supersession marker.

Exit codes (the contract the CI job and the unit tests pin):

- 0 — clean.
- 1 — findings: a malformed entry, a duplicate id, a missing or escaping
  path, or an architecture-map row with no entry.
- 2 — INDETERMINATE (fail closed): the catalogue or the map is missing, or
  the catalogue does not parse.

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

REQUIRED_FIELDS = ("id", "group", "name", "summary", "roots")
PATH_FIELDS = ("roots", "code", "docs", "adrs")


class CatalogueError(Exception):
    """The catalogue or the architecture map could not be read."""


def load_catalogue(path: Path | None = None) -> Any:
    """Parse the catalogue. ``None`` resolves the module default at call time."""
    target = CATALOGUE if path is None else path
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise CatalogueError(f"cannot read {target}: {exc}") from exc
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CatalogueError(f"cannot parse {target}: {exc}") from exc


def map_subsystems(path: Path | None = None) -> list[str]:
    """The subsystem names in the architecture map's first table."""
    target = ARCHITECTURE_MAP if path is None else path
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise CatalogueError(f"cannot read {target}: {exc}") from exc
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


def _resolve(root: Path, rel: str) -> tuple[Path | None, str | None]:
    if not rel:
        return None, "empty path"
    candidate = (root / rel).resolve()
    if candidate != root and root not in candidate.parents:
        return None, f"path escapes the repository root: {rel}"
    return candidate, None


def check_catalogue(data: Any, root: Path, map_names: list[str]) -> tuple[list[str], list[str]]:
    """Return ``(errors, warnings)`` for a parsed catalogue."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(data, dict):
        return ["the catalogue is not a mapping"], warnings
    for key in ("owner", "next_review"):
        if not data.get(key):
            errors.append(f"missing top-level {key!r}")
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
        label = str(identifier) if identifier else f"#{index}"
        for field in REQUIRED_FIELDS:
            if not entry.get(field):
                errors.append(f"entry {label}: missing required field {field!r}")
        if isinstance(identifier, str) and identifier:
            if identifier in seen:
                errors.append(f"duplicate id {identifier!r}")
            seen.add(identifier)
        name = entry.get("name")
        if isinstance(name, str) and name:
            entry_names.add(_normalise(name))
        roots = entry.get("roots")
        if not isinstance(roots, list) or not roots:
            errors.append(f"entry {label}: 'roots' must be a non-empty list")
        for field in PATH_FIELDS:
            values = entry.get(field) or []
            if not isinstance(values, list):
                errors.append(f"entry {label}: {field!r} must be a list")
                continue
            for rel in values:
                if not isinstance(rel, str):
                    errors.append(f"entry {label}: {field}: non-string path {rel!r}")
                    continue
                resolved, problem = _resolve(root, rel)
                if problem is not None:
                    errors.append(f"entry {label}: {field}: {problem}")
                elif resolved is not None and not resolved.exists():
                    errors.append(f"entry {label}: {field}: missing path {rel}")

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


def main(argv: list[str] | None = None) -> int:
    del argv  # no arguments; kept so the test can call main in-process
    try:
        data = load_catalogue()
        map_names = map_subsystems()
    except CatalogueError as exc:
        print(f"primitives-catalogue: {exc}", file=sys.stderr)
        return EXIT_INDETERMINATE
    errors, warnings = check_catalogue(data, ROOT, map_names)
    for warning in warnings:
        print(f"WARN: {warning}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        print(f"primitives-catalogue: {len(errors)} finding(s)", file=sys.stderr)
        return EXIT_FINDINGS
    entry_count = len(data["primitives"]) if isinstance(data, dict) else 0
    print(f"primitives-catalogue: clean ({entry_count} entries, {len(map_names)} map rows)")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
