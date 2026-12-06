"""Fill the PR template's eight sections into a Dependabot pull request body.

Issue #743 (owner ruling, option 1): Dependabot bodies carry none of the
template's headings, so the ``pr-template`` gate reds on them by design. The
checker stays universal and strict — no author class is exempt — so the gap is
closed on the body side: this script renders the eight always-required
sections from the pull request's own metadata (title, changed files, the
upstream links in the Dependabot body) and the issue reference the caller
supplies.

Honesty is the contract. The fill carries the dependency name, the from-to
range and links to the upstream notes; it asserts no verification for the
dependency itself, and where the metadata cannot be parsed it says so instead
of inventing a summary. The rendered body is graded with the same
``pr_template.validate`` CI grades with — twice, the second pass recording the
first pass's real result — and a body that fails is never written:

    python3 scripts/ci/bot_pr_autofill.py --title-file title.txt \
        --body-file body.md --changed-files files.txt --issue 751 \
        --out filled.md

Exit contract: 0 = the fill was written (or, with ``--skip-if-filled``, the
body already carries the sections and nothing was written); 1 = the fill
cannot be made honest, or the rendered body fails the template — fail closed,
an unverified body is never posted; 2 = the input could not be read (the
pr_template posture).
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

_BUMP_TITLE = re.compile(
    r"^chore\(deps(?:-dev)?\):\s*bump\s+(?P<dep>.+?)\s+from\s+(?P<old>\S+)\s+to\s+(?P<new>\S+)$"
)
_BUMP_BODY = re.compile(
    r"^Bumps\s+\[(?P<dep>[^\]]+)\]\((?P<url>https?://[^)]+)\)\s+"
    r"from\s+(?P<old>\S+)\s+to\s+(?P<new>\S+?)\.?\s*$",
    re.MULTILINE,
)
# Only note-bearing links ride into the fill, and only over http(s): the
# patterns cannot match a javascript: or data: URL, so nothing unsanitised
# from the untrusted Dependabot body reaches the posted text.
_MD_LINK = re.compile(r"\[[^\]]+\]\((https?://[^)\s]+)\)")
_HTML_LINK = re.compile(r'<a\s+href="(https?://[^"]+)"[^>]*>([^<]*)</a>')
_FILE_CAP = 6
_SELF_CHECK_FIRST = "running (first pass)"


def _load_checker() -> ModuleType:
    """Load the sibling checker by path, the way the unit tests load scripts."""
    spec = importlib.util.spec_from_file_location(
        "pr_template_for_autofill", Path(__file__).resolve().parent / "pr_template.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load the sibling pr_template checker")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_PR_TEMPLATE = _load_checker()


@dataclass(frozen=True)
class Bump:
    """What could be parsed out of the pull request, honestly optional."""

    dep: str | None
    old: str | None
    new: str | None
    links: tuple[tuple[str, str], ...]
    title: str

    @property
    def parsed(self) -> bool:
        return self.dep is not None and self.old is not None and self.new is not None


def _classify_link(label: str, url: str) -> str | None:
    low = f"{label} {url}".lower()
    if "/compare/" in url or "compare view" in low or "commits" in low:
        return "Commits"
    if "/releases" in low or "release notes" in low:
        return "Release notes"
    if "changelog" in low:
        return "Changelog"
    return None


def _upstream_links(body: str) -> tuple[tuple[str, str], ...]:
    """Note-bearing http(s) links from the Dependabot body, deduplicated."""
    candidates: list[tuple[str, str]] = []
    for url in _MD_LINK.findall(body):
        candidates.append(("", url))
    candidates.extend((anchor_text, href) for href, anchor_text in _HTML_LINK.findall(body))
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label, url in candidates:
        if url in seen:
            continue
        kind = _classify_link(label, url)
        if kind is None:
            continue
        seen.add(url)
        found.append((kind, url))
    return tuple(found[:4])


def parse_bump(title: str, body: str) -> Bump:
    """Extract the dependency, the from-to range and the upstream links.

    The title is tried first, then the body's ``Bumps [name](url) from X to
    Y`` line. When neither parses, the bump comes back unparsed and the render
    says so — no version is invented.
    """
    links = _upstream_links(body)
    match = _BUMP_TITLE.match(title.strip())
    if match is None:
        match = _BUMP_BODY.search(body)
    if match is not None:
        return Bump(
            dep=match.group("dep"),
            old=match.group("old"),
            new=match.group("new"),
            links=links,
            title=title.strip(),
        )
    return Bump(dep=None, old=None, new=None, links=links, title=title.strip())


def _files_sentence(changed: Sequence[str]) -> str:
    shown = [f"`{path}`" for path in changed[:_FILE_CAP]]
    rest = len(changed) - len(shown)
    more = f" (+{rest} more)" if rest > 0 else ""
    return ", ".join(shown) + more if shown else "no changed files were supplied"


def _ecosystem(changed: Sequence[str]) -> str:
    if changed and all(path.startswith(".github/workflows/") for path in changed):
        return "the GitHub Actions dependency set"
    if any(path in {"pyproject.toml", "uv.lock"} or path.endswith(".txt") for path in changed):
        return "the Python dependency set"
    return "the dependency files this pull request touches"


def _links_sentence(bump: Bump) -> str:
    if not bump.links:
        return (
            "Upstream links could not be extracted from the Dependabot body; "
            "the pull request's diff and its body history are the source of truth."
        )
    joined = " · ".join(f"[{kind}]({url})" for kind, url in bump.links)
    return f"Upstream notes: {joined}."


def _intent(bump: Bump, issue: int, mode: str) -> str:
    reference = f"Closes #{issue}." if mode == "closes" else f"Tracked under #{issue}."
    if bump.dep is not None and bump.old is not None and bump.new is not None:
        return (
            f"Dependabot bump of `{bump.dep}` from `{bump.old}` to `{bump.new}` — a "
            "dependency-only change: no first-party code changes in this pull request. "
            f"{reference}"
        )
    return (
        f'Dependabot dependency update ("{bump.title}") — a dependency-only change: '
        "no first-party code changes in this pull request. The from-to range could not "
        "be parsed from the title or the body, so none is asserted here; the pull "
        f"request's diff and its body history carry the ranges. {reference}"
    )


def _what_changed(bump: Bump, changed: Sequence[str]) -> str:
    files = _files_sentence(changed)
    links = _links_sentence(bump)
    if bump.dep is not None and bump.old is not None and bump.new is not None:
        move = f"`{bump.dep}` moves from `{bump.old}` to `{bump.new}`"
    else:
        move = "A Dependabot dependency update whose from-to ranges could not be parsed"
    return (
        f"{move} in {_ecosystem(changed)}: {files}.\n"
        f"{links} The original Dependabot body was replaced by this fill; its raw "
        "text stays in the pull request's body edit history."
    )


def _reversibility(bump: Bump) -> str:
    if bump.dep is not None and bump.old is not None:
        return (
            f"Two-way door: reverting the merge commit returns `{bump.dep}` to "
            f"`{bump.old}`. A dependency bump involves no data, no stored state "
            "and no migration."
        )
    return (
        "Two-way door: reverting the merge commit restores the previous dependency "
        "versions. No data, stored state or migration is involved."
    )


def render(
    bump: Bump,
    changed_files: Sequence[str],
    issue: int,
    issue_mode: str,
    self_check: str,
) -> str:
    """The eight template sections filled for one Dependabot pull request.

    ``self_check`` is the Verification row's first-pass result: the caller
    renders once to validate, then renders again with the real outcome, so the
    recorded claim is true of the exact bytes posted.
    """
    return f"""\
## Intent

{_intent(bump, issue, issue_mode)}

## What changed

{_what_changed(bump, changed_files)}

## System recap

None.

## Principles check

A dependency-version change touches no hard invariant and no CLAUDE.md
principle; the machine checks remain this pull request's own CI lanes.

## Verification

| Command | Result |
| --- | --- |
| `scripts/ci/pr_template.py` over the posted body and its changed files | {self_check} |
| the pull request's CI lanes (`ci.yml`, `codeql`) | outcomes on the Checks tab; not asserted |

## Reversibility

{_reversibility(bump)}

## Cleanup

- [x] Nothing left over.
- [ ] Removed in this change:
- [ ] Left for later:

## Deferrals, decisions and reviewer notes

Body filled by the bot-pr-autofill workflow (`scripts/ci/bot_pr_autofill.py`,
issue #743): the sections carry parsed bump facts only, and no verification of
the dependency itself is asserted in this body. The original Dependabot body
was replaced — its upstream links live in What changed, and the raw body stays
in the pull request's edit history. A Dependabot recreate that restores the
raw body reds the template check until the workflow is re-run. Review of the
bump stays with the pull request's merge battery.
"""


def validate_fill(
    body: str,
    *,
    changed_files: Sequence[str] = (),
    base_ref: str = "main",
    default_ref: str = "main",
) -> list[Any]:
    """Grade the rendered body with the same checker CI grades with."""
    return list(
        _PR_TEMPLATE.validate(
            body, changed_files=changed_files, base_ref=base_ref, default_ref=default_ref
        )
    )


def already_filled(body: str) -> bool:
    """True when the body already carries the template's Intent heading."""
    return "intent" in _PR_TEMPLATE.split_sections(body)


def _report(problems: Sequence[Any]) -> None:
    print(
        f"bot-pr-autofill: {len(problems)} problem(s) — refusing to write a fill "
        "that fails the template",
        file=sys.stderr,
    )
    for problem in problems:
        print(f"  - {problem.section}: {problem.detail}", file=sys.stderr)


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as error:
        print(f"bot-pr-autofill: cannot read {path}: {error}", file=sys.stderr)
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fill the PR template's eight sections into a Dependabot body."
    )
    parser.add_argument("--title-file", required=True, help="file holding the pull request title")
    parser.add_argument("--body-file", required=True, help="file holding the pull request body")
    parser.add_argument(
        "--changed-files",
        default=None,
        help="file listing the pull request's changed paths, one per line",
    )
    parser.add_argument("--base-ref", default="main", help="the pull request's base branch")
    parser.add_argument("--default-ref", default="main", help="the repository's default branch")
    parser.add_argument("--issue", required=True, type=int, help="tracker issue to reference")
    parser.add_argument(
        "--issue-mode",
        choices=("closes", "ref"),
        default="closes",
        help="Closes #N when the fill's issue closes on merge, a bare reference otherwise",
    )
    parser.add_argument(
        "--skip-if-filled",
        action="store_true",
        help="exit 0 without writing when the body already carries the sections",
    )
    parser.add_argument("--out", required=True, help="file to write the filled body to")
    args = parser.parse_args(argv)

    title = _read(str(args.title_file))
    body = _read(str(args.body_file))
    if title is None or body is None:
        return 2
    changed: tuple[str, ...] = ()
    if args.changed_files is not None:
        raw = _read(str(args.changed_files))
        if raw is None:
            return 2
        changed = tuple(line.strip() for line in raw.splitlines() if line.strip())

    if args.skip_if_filled and already_filled(body):
        print("bot-pr-autofill: body already carries the template sections; nothing to do")
        return 0

    bump = parse_bump(title, body)
    draft = render(bump, changed, args.issue, args.issue_mode, _SELF_CHECK_FIRST)
    problems = validate_fill(
        draft, changed_files=changed, base_ref=str(args.base_ref), default_ref=str(args.default_ref)
    )
    if problems:
        _report(problems)
        return 1
    self_check = (
        "passed — 0 problems, run by bot-pr-autofill on these exact bytes before "
        "posting (a check of this body, not of the dependency)"
    )
    final = render(bump, changed, args.issue, args.issue_mode, self_check)
    problems = validate_fill(
        final, changed_files=changed, base_ref=str(args.base_ref), default_ref=str(args.default_ref)
    )
    if problems:
        _report(problems)
        return 1
    Path(args.out).write_text(final, encoding="utf-8")
    scope = bump.dep if bump.parsed and bump.dep else "unparsed update"
    print(f"bot-pr-autofill: filled body for {scope} written to {args.out} (issue #{args.issue})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
