"""CI gate: the primitives catalogue (BP-0152 rule 6, with rule 7's map sync).

``docs/internal/primitives.yaml`` is the gateway's one catalogue of building
blocks (BP-0152 rule 1). This check proves the parts a machine can prove:

- the file parses and carries an owner and a review date;
- every entry has an id, group, name, summary and at least one root;
- every value the checker compares or formats is a string: an entry's ``id``,
  ``group``, ``name`` and ``summary``, and the catalogue's ``owner`` and
  ``next_review``. A value YAML parsed as anything else — a number, a bool, an
  unquoted date, a mapping or a list — is refused by field name;
- no mapping gives a key twice. An entry that says ``id`` again, in any spelling
  the loader builds as one key, is refused at the load, and the line names the
  key and the line of each occurrence;
- no scalar carries a standard tag its text cannot fill, one the catalogue writes
  (``!!int not-a-number``, ``!!bool maybe``) or one the resolver picks for a plain
  scalar (``2026-13-01``). It is refused at the load, as a value and as a key, and
  the line names the tag, the text and where it sits;
- ids are unique;
- every path in ``roots``, ``code``, ``docs`` and ``adrs`` exists and stays inside
  the repository. The text of a path is read first, under the rules of both
  platforms, and one that leaves a root on either is refused before the filesystem
  is asked about it: one that is absolute, climbs with ``..``, or names a drive, a
  UNC or device prefix, or a root with a leading backslash. A path that passes is
  resolved, and so is the root, the same way; one that resolves outside the root is
  refused, which is where a symbolic link is caught;
- every row of ``docs/internal/architecture-map.md`` has an entry;
- the catalogue and the architecture map are read only where they resolve inside the
  repository. Each is resolved with the root and refused when it resolves outside it,
  which is how a symbolic link leaves it, and is then read at the path it resolved to.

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

What the containment does not catch: each path is resolved once and the tree is not
locked, so a directory that is replaced by a link after its resolution is followed
by the call that follows it, the read of the catalogue and of the map included. The
resolved path and the resolved root are compared as text, so on a filesystem that
ignores case a link whose target spells the root in another case is refused as
outside. A drive is read at the start of a path alone. A ``path`` a caller gives
``load_catalogue`` or ``map_subsystems`` is that caller's own location: it is read as
it is given.

Also not refused, because no one mapping gives the key twice:

- a key that repeats across an ``!!omap`` or ``!!pairs`` value. The loader
  builds each as a sequence of one-pair mappings;
- a key that two merge sources give. The mapping takes its own. Of the sources,
  a list merge keeps the earlier anchor's value and two merge keys in one
  mapping keep the later key's: the merge's own rules, and not a repeat of one
  mapping's pairs.

Also not refused: a scalar under a tag whose constructor does not raise for its
text. The check is the constructor's own refusal. ``!!null anything`` builds ``None``
and ``!!str`` builds its text, and neither is refused at the load. Where the checker
reads the field, the typed refusal names the value the tag built, ``None`` as missing
or empty; where it does not read the field, nothing does.

The loader is PyYAML. Its default keeps the later value of a key one mapping
gives twice and drops the earlier one without a word, so an entry could say
``id`` again and its identity would be replaced with no refusal.
``_UniqueKeyLoader`` refuses the key instead, in every mapping of the document
and as the loader builds it: ``id`` and ``"id"`` are one key, and so are ``id``
and ``id `` with a trailing space.

The same loader refuses a scalar whose standard tag its text cannot fill,
whether the catalogue writes the tag (``!!int not-a-number``) or the resolver
picks it for a plain scalar (``2026-13-01``). PyYAML's constructors for ``!!int``,
``!!float``, ``!!bool`` and ``!!timestamp`` raise a plain ``ValueError``,
``IndexError``, ``KeyError`` or ``AttributeError`` for such a text. None is a
``yaml.YAMLError``, so no handler around the load named it and the run ended as a
traceback. ``_refuse_unfillable`` wraps each of the four constructors for this
loader alone, and the refusal is a ``ConstructorError`` that names the tag as the
loader resolved it, the scalar's text and the node's mark.

Exit codes (the contract the CI job and the unit tests pin):

- 0 — clean.
- 1 — findings: a malformed or mistyped entry, a duplicate id, a missing or
  escaping path, a listed path the filesystem will not examine, the catalogue or
  the architecture map resolving outside the repository, or an architecture-map
  row with no entry.
- 2 — INDETERMINATE (fail closed): the catalogue or the map is missing, cannot be
  read as UTF-8, or cannot be resolved with the repository root, or the catalogue
  does not parse, gives one key twice in one mapping, holds a scalar whose standard
  tag its text cannot fill, or is nested past the loader's limit.

Run locally: ``uv run python scripts/check_primitives_catalogue.py``.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path, PurePosixPath, PureWindowsPath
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


class ContainmentError(CatalogueError):
    """A file the checker reads resolves outside the repository root.

    A ``CatalogueError``, so a caller that names that type meets this refusal too. A
    class of its own, so ``main`` can give it the exit code of a finding: an escape is
    a defect in what was committed, where a file that cannot be read or parsed is not.
    """


def _reason(exc: OSError | ValueError) -> str:
    """The text a problem line carries for an exception a path operation raises.

    An ``OSError`` names the file's absolute path in its own text, so the line takes
    the filesystem's reason and not that. A ``ValueError``, which ``Path.resolve()``
    raises for a path holding a NUL, has no reason of the filesystem's and names no
    path: its own text is the line's.
    """
    if isinstance(exc, OSError):
        return exc.strerror or str(exc)
    return str(exc)


def _cannot_read(target: Path, exc: OSError | ValueError) -> CatalogueError:
    """The refusal for a file the checker cannot read."""
    if isinstance(exc, UnicodeDecodeError):
        return CatalogueError(f"cannot read {target}: not UTF-8 text: {exc}")
    return CatalogueError(f"cannot read {target}: {_reason(exc)}")


_NUL_REASON = "embedded null character in path"


def _carries_nul(text: str) -> bool:
    """True when a path's text holds a NUL, which the filesystem cannot be asked about.

    A path holding a NUL reads differently on the two platforms, and the
    difference is not one the checker can resolve after the fact. POSIX raises
    ``ValueError``, which the ``OSError | ValueError`` arms name; the Windows
    API cuts the text at the NUL, so the call runs against the path as it was
    before the NUL, and the checker would judge a file the catalogue did not
    list — a ``missing path`` for an entry that carries no such path, or a
    containment refusal the entry's own text does not carry. So the text alone
    refuses here, before the filesystem is asked, naming the ``_NUL_REASON``
    rather than the caught exception's text: a POSIX ``ValueError`` carries the
    interpreter's syscall prefix (``lstat:``, ``stat:``, ``readlink:``), which
    differs by call site, and dropping it keeps one line on every platform.
    The exit code and the reason's words are what the POSIX arms already gave.
    It is the ``_escapes_root`` rule again: the text alone decides what the
    host that opens the path cannot agree on with the host that checks it.

    What it does not catch: a path the filesystem refuses for another reason —
    the ``OSError`` and ``ValueError`` arms name those — and a path a caller
    gives ``load_catalogue`` or ``map_subsystems``, which is read as it is
    given.
    """
    return "\x00" in text


# PyYAML ships no stubs in this repository, and the import above is already
# ignored as untyped. So the typing gate reads the base as ``Any``, where at
# runtime the class is a ``SafeLoader`` subclass. The code is exact: the gate
# reports the ignore as unused the day stubs arrive.
class _UniqueKeyLoader(yaml.SafeLoader):  # type: ignore[misc]
    """A ``SafeLoader`` that refuses a key one mapping gives twice.

    PyYAML builds each mapping as a ``dict``, so a key the mapping gives twice keeps
    the later value and the earlier one is lost without a word. An entry could say
    ``id`` again, and a reader would see one id where the checker approved another.

    The keys are compared as the loader builds them, which is the comparison the
    ``dict`` itself makes: ``id`` and ``"id"`` are one key, and so are ``id`` and
    ``id `` with a trailing space. Every mapping the loader builds is scanned, one
    the checker never reads and one that exists only as a merge value included:
    ``flatten_mapping`` runs for each of them, and it is the only method that
    reaches the second, which the loader flattens and never constructs.

    The scan reads the pairs the mapping held before the base class put another
    mapping's pairs in front of them. A merged pair that the mapping gives again is
    an override and not a repeat. It runs once per mapping, at the mapping's first
    visit: a merge source is flattened for the mapping that merges it before it is
    constructed on its own, and by then its pairs hold the pairs it merged. ``<<``
    is skipped, because it is the merge key and not a key of the mapping. The value
    key ``=`` needs no case: the base class re-tags it as a string before the scan
    builds it. A key the loader cannot hash raises from the lookup, and is left to
    the loader's own refusal, ``found unhashable key``.

    The loader also refuses a scalar whose standard tag its text cannot fill, as a
    value and as a key, whether the catalogue writes the tag or the resolver picks it.
    ``_refuse_unfillable`` states what that check catches and what it leaves to the
    loader's own refusals; it is registered on this class, so ``yaml.SafeLoader`` and the
    other loaders keep their own constructors.
    """

    def __init__(self, stream: Any) -> None:
        super().__init__(stream)
        self._scanned: set[yaml.MappingNode] = set()

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        first_visit = node not in self._scanned
        own = list(node.value) if first_visit else []
        super().flatten_mapping(node)
        if not first_visit:
            return
        self._scanned.add(node)
        first_at: dict[Any, Any] = {}
        for key_node, _value_node in own:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue
            key = self.construct_object(key_node)
            try:
                repeated = key in first_at
            except TypeError:
                continue
            if repeated:
                raise yaml.constructor.ConstructorError(
                    None,
                    None,
                    f"found duplicate key {key!r} in a mapping (first given at line "
                    f"{first_at[key].line + 1}, column {first_at[key].column + 1})",
                    key_node.start_mark,
                )
            first_at[key] = key_node.start_mark


#: The classes each standard tag's constructor raises when a scalar's text cannot fill the
#: tag, in PyYAML 6.0.3, the version the ``primitives-catalogue`` CI job installs. Measured
#: through the plain loader on Python 3.13, 3.14 and 3.15: these classes and no other. One
#: row per tag, and only the classes that tag raises. An empty text raises ``IndexError``
#: under ``int`` and ``float``; a text that is no number raises ``ValueError`` under both; a
#: text that is no bool raises ``KeyError``; and a text that is no timestamp raises
#: ``AttributeError``, or ``ValueError`` when a part is out of range. No class is caught
#: under a tag that does not raise it.
_UNFILLABLE: dict[str, tuple[type[Exception], ...]] = {
    "tag:yaml.org,2002:int": (ValueError, IndexError),
    "tag:yaml.org,2002:float": (ValueError, IndexError),
    "tag:yaml.org,2002:bool": (KeyError,),
    "tag:yaml.org,2002:timestamp": (AttributeError, ValueError),
}


def _refuse_unfillable(tag: str) -> Callable[[Any, yaml.Node], Any]:
    """A constructor for ``tag`` that refuses a text the tag cannot hold.

    It calls the base constructor and lets its value through untouched, so a text that fills
    the tag builds what it always built. Only when the base constructor raises one of the
    tag's own classes in ``_UNFILLABLE`` does it raise a ``ConstructorError`` instead, which
    is a ``yaml.YAMLError``: each load site's handler already names it, and no handler widens.
    The line carries the tag as the loader resolved it, the scalar's text and the node's mark.
    The raw exception carries none of the three, so it is the cause and not the text.

    The check sits on the tag, so it meets the scalar however it was typed: with the tag
    written in the catalogue, and plain, where the resolver picks the same tag for a text
    such as ``2026-13-01``.

    What it does not catch: a refusal the base constructor makes itself, such as a sequence
    or a mapping under the tag, which is a ``ConstructorError`` already; any class outside the
    tag's row; and a tag that is not in ``_UNFILLABLE``, whose constructor does not raise.
    """
    build = yaml.constructor.SafeConstructor.yaml_constructors[tag]

    def construct(loader: Any, node: yaml.Node) -> Any:
        try:
            return build(loader, node)
        except _UNFILLABLE[tag] as exc:
            raise yaml.constructor.ConstructorError(
                None,
                None,
                f"found a scalar {node.value!r} that cannot fill its tag {tag}",
                node.start_mark,
            ) from exc

    return construct


for _tag in _UNFILLABLE:
    _UniqueKeyLoader.add_constructor(_tag, _refuse_unfillable(_tag))


def load_catalogue(path: Path | None = None) -> Any:
    """Parse the catalogue, refusing a key one mapping gives twice and a scalar its tag
    cannot fill.

    ``None`` reads the module default, looked up at call time and then resolved by
    ``_contained``: refused when it resolves outside the repository, and read where it
    resolves. A ``path`` given is the caller's own location, and is read as it is given.

    The loader is driven as ``yaml.safe_load`` drives one, through ``get_single_data``
    and ``dispose``, and not through ``yaml.load`` itself: the lint reports a
    ``yaml.load`` whose loader is neither ``SafeLoader`` nor ``CSafeLoader``, and this
    one is a subclass.
    """
    target = CATALOGUE if path is None else path
    read_at = _contained(target) if path is None else target
    try:
        text = read_at.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise _cannot_read(target, exc) from exc
    try:
        loader = _UniqueKeyLoader(text)
        try:
            return loader.get_single_data()
        finally:
            loader.dispose()
    except yaml.YAMLError as exc:
        raise CatalogueError(f"cannot parse {target}: {exc}") from exc
    except RecursionError as exc:
        raise CatalogueError(f"cannot parse {target}: nested too deeply to load: {exc}") from exc


def map_subsystems(path: Path | None = None) -> list[str]:
    """The subsystem names in the architecture map's first table.

    ``None`` reads the module default through ``_contained``, as ``load_catalogue`` does:
    refused when it resolves outside the repository, and read where it resolves.
    """
    target = ARCHITECTURE_MAP if path is None else path
    read_at = _contained(target) if path is None else target
    try:
        lines = read_at.read_text(encoding="utf-8").splitlines()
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


def _escapes_root(rel: str) -> bool:
    """True when the text of a listed path leaves a repository root on either platform.

    The check asserts existence relative to the repository root, and a path that
    leaves it would silently assert against the host filesystem instead. The text
    alone decides here, so such a path is refused before the filesystem is asked
    about it. The text is read under the rules of both platforms. Under POSIX it
    leaves a root when it is absolute or has a ``..`` component. Under Windows it
    leaves a root when it names a drive, which a drive letter and a colon give and so
    do the two leading backslashes of a UNC or a device path; when it is rooted, with
    a leading backslash; and when it has a ``..`` component, which backslashes write.
    Each of those is an ordinary file name on POSIX. One rule on every platform keeps
    a catalogue from carrying a path that means one thing on the host that checks it
    and another on the host that opens it.

    What it does not catch: a path that leaves the root through a symbolic link,
    which its text does not show. ``_resolve`` resolves each path that passes here and
    refuses one that resolves outside the root. A drive is read at the start of a path
    alone, and a name that is a device on Windows (``NUL``) names no drive and no root.
    """
    posix, windows = PurePosixPath(rel), PureWindowsPath(rel)
    return (
        posix.is_absolute()
        or ".." in posix.parts
        or bool(windows.drive)
        or bool(windows.root)
        or ".." in windows.parts
    )


def _resolve_root(root: Path) -> tuple[Path | None, str | None]:
    """The root with its links resolved, or the finding that names why it could not be.

    ``_resolve`` compares a listed path's resolution with this and not with the root
    as it was given. The two are then one kind of path, so a root reached through a
    link is its own root and its paths are not refused for the way the root is
    spelled.

    A root whose text holds a NUL cannot be resolved on either platform's rules:
    ``_carries_nul`` refuses it before the filesystem is asked, with the NUL
    reason, so no listed path is judged under it.
    """
    if _carries_nul(str(root)):
        return None, f"cannot resolve the repository root: {_NUL_REASON}"
    try:
        return root.resolve(), None
    except (OSError, ValueError) as exc:
        return None, f"cannot resolve the repository root: {_reason(exc)}"


def _contained(target: Path) -> Path:
    """``target`` as it resolves, when that is inside the repository.

    The checker reads two files, the catalogue and the architecture map, and each is
    read through this. It is resolved with ``ROOT``, the same way, and refused when it
    resolves outside the root. The caller then reads the path this returns and not
    ``target``, so a link is followed once, here, and not a second time after the
    check. The line names ``target`` and not where it resolved to: a host path outside
    the checkout does not reach the log.

    The two files are the checker's own. No catalogue value reaches either path, and a
    ``path`` a caller gives ``load_catalogue`` or ``map_subsystems`` is that caller's
    own location: it is read as it is given, and not through this.

    A root that cannot be resolved names no inside, so the read is refused as one that
    cannot be made. That is a plain ``CatalogueError`` and not a containment refusal:
    no path was found to leave the root. A root or a target whose text holds a NUL
    cannot be resolved either — ``_carries_nul`` refuses it the same way, before the
    filesystem is asked, where Windows would otherwise answer a containment question
    about a path the entry does not carry.

    What it does not catch: a tree that changes between this resolution and the read.
    """
    if _carries_nul(str(target)) or _carries_nul(str(ROOT)):
        raise _cannot_read(target, ValueError(_NUL_REASON))
    try:
        resolved_root, resolved = ROOT.resolve(), target.resolve()
    except (OSError, ValueError) as exc:
        raise _cannot_read(target, exc) from exc
    if not resolved.is_relative_to(resolved_root):
        raise ContainmentError(f"cannot read {target}: it resolves outside the repository root")
    return resolved


def _resolve(root: Path, rel: str) -> tuple[Path | None, str | None]:
    """A listed path resolved under ``root``, or the finding that refuses it.

    ``root`` is the repository root as ``_resolve_root`` resolved it. The text is read
    first, so a path that leaves a root on either platform is refused before the
    filesystem is asked. What passes is resolved and compared with the root, which is
    where a symbolic link is caught. The path returned is the one that resolved: the
    caller probes that one, and not the path as it was listed.
    """
    if _escapes_root(rel):
        return None, f"path escapes the repository root: {rel}"
    if _carries_nul(rel):
        return None, f"cannot examine path {rel}: {_NUL_REASON}"
    try:
        candidate = (root / rel).resolve()
    except (OSError, ValueError) as exc:
        return None, f"cannot examine path {rel}: {_reason(exc)}"
    if candidate != root and root not in candidate.parents:
        return None, f"path escapes the repository root: {rel}: it resolves outside it"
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
    """Return ``(errors, warnings)`` for a parsed catalogue.

    The root is resolved once, by ``_resolve_root``, and every listed path is resolved
    and judged under that. A root that cannot be resolved is named once: no listed path
    is judged under it, and the findings that read no path are still given.
    """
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

    resolved_root, root_problem = _resolve_root(root)
    if root_problem is not None:
        errors.append(root_problem)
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
        elif resolved_root is not None:
            _check_paths(errors, resolved_root, label, "roots", roots)
        for field in OPTIONAL_PATH_FIELDS:
            values = entry.get(field)
            if values is None or resolved_root is None:
                continue
            if not isinstance(values, list):
                errors.append(f"entry {label}: {field!r} must be a list")
                continue
            _check_paths(errors, resolved_root, label, field, values)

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


def _findings(errors: list[str]) -> int:
    """Print each finding as one line, the count after them, and answer the finding exit."""
    for error in errors:
        print(f"ERROR: {_one_line(error)}", file=sys.stderr)
    print(f"primitives-catalogue: {len(errors)} finding(s)", file=sys.stderr)
    return EXIT_FINDINGS


def main(argv: list[str] | None = None) -> int:
    del argv  # no arguments; kept so the test can call main in-process
    try:
        data = load_catalogue()
        map_names = map_subsystems()
    except ContainmentError as exc:
        return _findings([str(exc)])
    except CatalogueError as exc:
        print(f"primitives-catalogue: {_one_line(str(exc))}", file=sys.stderr)
        return EXIT_INDETERMINATE
    errors, warnings = check_catalogue(data, ROOT, map_names)
    for warning in warnings:
        print(f"WARN: {_one_line(warning)}")
    if errors:
        return _findings(errors)
    entry_count = len(data["primitives"]) if isinstance(data, dict) else 0
    print(f"primitives-catalogue: clean ({entry_count} entries, {len(map_names)} map rows)")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
