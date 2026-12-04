"""Grade a pull request body against the repository's PR template.

`.github/PULL_REQUEST_TEMPLATE.md` is the rubric a change is graded against
(agentpractices BP-0153), not a form to skip. This checker refuses a body whose
required sections are absent or empty, so the template is enforced rather than
trusted. It reads only the body text, the pull request's changed-file list and
its base ref, so it runs the same way locally:

    python3 scripts/ci/pr_template.py --body-file body.md \
        --changed-files changed.txt --base-ref main

Exit contract: 0 = the body satisfies the template; 1 = it does not;
2 = the input could not be read (fail closed, the sdk-drift posture).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*$")
_FENCE = re.compile(r"^[ \t]*(?:```|~~~)")
_ISSUE_REF = re.compile(r"(?<![\w#])#\d+|/issues/\d+")
_TICKED = re.compile(r"^[ \t]*[-*][ \t]+\[[xX]\][ \t]*(.*)$")
_UNTICKED = re.compile(r"^[ \t]*[-*][ \t]+\[ \][ \t]*(.*)$")
_SEPARATOR = re.compile(r"^[ \t]*\|[\s:|-]+\|[ \t]*$")

# A section whose whole content is one of these words declares "nothing here",
# which is a valid answer for the sections where nothing may apply.
_NONE_WORDS = frozenset({"none", "none.", "n/a", "n/a.", "nothing", "nothing."})
# A verification cell holding one of these is a placeholder, not a result.
_NOT_A_RESULT = frozenset({"", "-", "--", "—", "n/a", "na", "none", "tbd", "todo", "..."})
_GRADES = frozenset({"composes", "extends", "adds"})


@dataclass(frozen=True)
class SectionRule:
    key: str
    heading: str
    prefix: bool = False


@dataclass(frozen=True)
class Problem:
    section: str
    detail: str


# The template's required sections, in the template's order. The last two are
# conditional: the SDK pointer applies only when `packages/sdk` changed, and
# the stack base only when the pull request targets a non-default branch.
RULES: tuple[SectionRule, ...] = (
    SectionRule("Intent", "intent"),
    SectionRule("What changed", "what changed"),
    SectionRule("System recap", "system recap"),
    SectionRule("Principles check", "principles check"),
    SectionRule("Verification", "verification"),
    SectionRule("Reversibility", "reversibility"),
    SectionRule("Cleanup", "cleanup"),
    SectionRule(
        "Deferrals, decisions and reviewer notes", "deferrals, decisions and reviewer notes"
    ),
    SectionRule("SDK pointer", "sdk pointer", prefix=True),
    SectionRule("Stack base", "stack base", prefix=True),
)


def _normalise(text: str) -> str:
    return " ".join(text.strip().lower().split())


def _is_none(content: str) -> bool:
    return _normalise(content) in _NONE_WORDS


def split_sections(body: str) -> dict[str, str]:
    """Map each normalised level-2 heading to its content.

    HTML comments are removed first (template guidance is not content), and a
    heading-shaped line inside a fenced block does not open a section.
    """
    text = _COMMENT.sub("", body)
    sections: dict[str, list[str]] = {}
    current: str | None = None
    fenced = False
    for line in text.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced:
            heading = _HEADING.match(line)
            if heading is not None:
                current = _normalise(heading.group(1))
                sections.setdefault(current, [])
                continue
        if current is not None:
            sections[current].append(line)
    return {key: "\n".join(lines).strip() for key, lines in sections.items()}


def _find_section(sections: dict[str, str], rule: SectionRule) -> tuple[bool, str]:
    if not rule.prefix:
        return rule.heading in sections, sections.get(rule.heading, "")
    matches = [content for name, content in sections.items() if name.startswith(rule.heading)]
    if not matches:
        return False, ""
    return True, max(matches, key=len)


def table_rows(content: str) -> list[list[str]]:
    """Data rows of every markdown table in the content.

    A row counts as a data row only when it follows a header separator line, so
    a header or a placeholder table with no rows yields no rows.
    """
    rows: list[list[str]] = []
    lines = content.splitlines()
    index = 0
    while index < len(lines) - 1:
        if lines[index].strip().startswith("|") and _SEPARATOR.match(lines[index + 1]):
            index += 2
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append([cell.strip() for cell in lines[index].strip().strip("|").split("|")])
                index += 1
            continue
        index += 1
    return rows


def _check_intent(content: str) -> str | None:
    if not content:
        return "state what the change is for, in one or two sentences"
    if _ISSUE_REF.search(content) is None:
        return "link the tracker issue (#N) — every pull request references one"
    return None


def _check_what_changed(content: str) -> str | None:
    if not content:
        return "describe what changed, in plain terms"
    return None


def _check_system_recap(content: str) -> str | None:
    if not content:
        return "name the building blocks the change touches, or write None."
    if _is_none(content):
        return None
    for row in table_rows(content):
        if len(row) >= 3 and row[0] and row[1].rstrip(".").lower() in _GRADES and row[2]:
            return None
    return (
        "add a row with the building block, its grade (composes, extends or adds) "
        "and what it does here — or write None."
    )


def _check_principles(content: str) -> str | None:
    if not content:
        return "name the invariants and principles the change touches, or write None."
    return None


def _check_verification(content: str) -> str | None:
    if not content:
        return "record the commands you ran and their results"
    for row in table_rows(content):
        if len(row) >= 2 and row[0] and _normalise(row[1]) not in _NOT_A_RESULT:
            return None
    return (
        "record each command and its result in the table — a result is not a claim "
        '("N/A" and "TODO" do not count)'
    )


def _check_reversibility(content: str) -> str | None:
    if not content:
        return "say whether the change is a one-way or a two-way door, and what cannot be undone"
    return None


def _check_cleanup(content: str) -> str | None:
    ticked = [
        match.group(1).strip()
        for match in (_TICKED.match(line) for line in content.splitlines())
        if match is not None
    ]
    if len(ticked) != 1:
        return (
            "tick exactly one cleanup option (nothing left over, removed here, or left for later)"
        )
    if _normalise(ticked[0]).startswith("left for later") and _ISSUE_REF.search(content) is None:
        return "a follow-up left for later needs its tracking issue (#N)"
    return None


def _check_deferrals(content: str) -> str | None:
    if not content:
        return "record deferrals and decisions, or write None."
    return None


def _check_sdk(content: str) -> str | None:
    lines = content.splitlines()
    ticked = sum(1 for line in lines if _TICKED.match(line))
    unticked = sum(1 for line in lines if _UNTICKED.match(line))
    if ticked + unticked < 3:
        return (
            "keep the three SDK steps: the SDK PR opened first, the pointer and pin "
            "advanced in the same commit, and the standards check passed"
        )
    if unticked:
        return (
            "tick every SDK step (SDK PR opened first, pointer and pin in one commit, check passed)"
        )
    return None


def _check_stack_base(content: str) -> str | None:
    if not content:
        return "name the predecessor branch this pull request is stacked on"
    return None


_CHECKS: dict[str, Callable[[str], str | None]] = {
    "Intent": _check_intent,
    "What changed": _check_what_changed,
    "System recap": _check_system_recap,
    "Principles check": _check_principles,
    "Verification": _check_verification,
    "Reversibility": _check_reversibility,
    "Cleanup": _check_cleanup,
    "Deferrals, decisions and reviewer notes": _check_deferrals,
    "SDK pointer": _check_sdk,
    "Stack base": _check_stack_base,
}


def _required(rule: SectionRule, *, sdk_changed: bool, stacked: bool) -> bool:
    if rule.key == "SDK pointer":
        return sdk_changed
    if rule.key == "Stack base":
        return stacked
    return True


def validate(
    body: str,
    *,
    changed_files: Sequence[str] = (),
    base_ref: str = "main",
    default_ref: str = "main",
) -> list[Problem]:
    """Every way the body fails the template, in template order (empty = pass)."""
    sections = split_sections(body)
    sdk_changed = any(
        path == "packages/sdk" or path.startswith("packages/sdk/") for path in changed_files
    )
    stacked = bool(base_ref) and base_ref != default_ref
    problems: list[Problem] = []
    for rule in RULES:
        if not _required(rule, sdk_changed=sdk_changed, stacked=stacked):
            continue
        present, content = _find_section(sections, rule)
        if not present:
            problems.append(Problem(rule.key, "section is missing — restore the template heading"))
            continue
        detail = _CHECKS[rule.key](content)
        if detail is not None:
            problems.append(Problem(rule.key, detail))
    return problems


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as error:
        print(f"pr-template: cannot read {path}: {error}", file=sys.stderr)
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Grade a pull request body against the repository's PR template."
    )
    parser.add_argument("--body-file", required=True, help="file holding the pull request body")
    parser.add_argument(
        "--changed-files",
        default=None,
        help="file listing the pull request's changed paths, one per line",
    )
    parser.add_argument("--base-ref", default="main", help="the pull request's base branch")
    parser.add_argument("--default-ref", default="main", help="the repository's default branch")
    args = parser.parse_args(argv)

    body = _read(str(args.body_file))
    if body is None:
        return 2
    changed: tuple[str, ...] = ()
    if args.changed_files is not None:
        raw = _read(str(args.changed_files))
        if raw is None:
            return 2
        changed = tuple(line.strip() for line in raw.splitlines() if line.strip())

    problems = validate(
        body,
        changed_files=changed,
        base_ref=str(args.base_ref),
        default_ref=str(args.default_ref),
    )
    if not problems:
        print(
            f"pr-template: body satisfies the template ({len(changed)} changed file(s) inspected)"
        )
        return 0
    annotated = os.environ.get("GITHUB_ACTIONS") == "true"
    print(f"pr-template: {len(problems)} problem(s) in the pull request body", file=sys.stderr)
    for problem in problems:
        line = f"{problem.section}: {problem.detail}"
        if annotated:
            print(f"::error::pr template — {line}")
        print(f"  - {line}", file=sys.stderr)
    print(
        "Fill .github/PULL_REQUEST_TEMPLATE.md into the pull request body and edit it.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
