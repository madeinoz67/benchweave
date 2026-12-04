"""The PR body gate: the template is the rubric, and an empty required section
is refused (agentpractices BP-0153 rule 8).

The shipped template is part of the test surface: the heading-match pin reds if
a template heading is renamed without the checker, and the unfilled template
must fail every always-required section.
"""

from __future__ import annotations

import functools
import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "pr_template.py"
TEMPLATE = ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md"

REQUIRED = (
    "Intent",
    "What changed",
    "System recap",
    "Principles check",
    "Verification",
    "Reversibility",
    "Cleanup",
    "Deferrals, decisions and reviewer notes",
)
SDK_HEADING = "SDK pointer (only if `packages/sdk` changed)"
STACK_HEADING = "Stack base (only for PR stacks)"

GOOD = """\
## Intent

Add a PR body gate so an empty required section reds the check. Closes #701.

## What changed

The template gains guidance; a checker and a workflow enforce it.

## System recap

| Building block | Grade | What it does here |
| --- | --- | --- |
| Controller | composes | grades the pull request body |

## Principles check

None.

## Verification

| Command | Result |
| --- | --- |
| `uv run ruff check .` | 0 |
| `uv run mypy` (fresh cache) | 0 |
| `uv run pytest tests/unit/test_pr_template.py -q` | 15 passed |

## Reversibility

Two-way door: revert the commit.

## Cleanup

- [x] Nothing left over.
- [ ] Removed in this change:
- [ ] Left for later:

## Deferrals, decisions and reviewer notes

None.

## SDK pointer (only if `packages/sdk` changed)

- [ ] SDK commit pushed and its PR opened first:
- [ ] Submodule gitlink and `.gitmodules` pin advanced in the same commit (issue #408)
- [ ] `make check-sdk-standards` passed

## Stack base (only for PR stacks)
"""


@functools.lru_cache(maxsize=1)
def _module() -> Any:
    spec = importlib.util.spec_from_file_location("pr_template_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered before exec so the dataclass machinery can resolve string
    # annotations through sys.modules (importlib documented requirement).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _problems(
    body: str,
    *,
    changed: tuple[str, ...] = (),
    base_ref: str = "main",
) -> list[Any]:
    return list(_module().validate(body, changed_files=changed, base_ref=base_ref))


def _sections(problems: list[Any]) -> set[str]:
    return {problem.section for problem in problems}


def _span(body: str, heading: str) -> tuple[int, int] | None:
    lines = body.splitlines()
    start: int | None = None
    for index, line in enumerate(lines):
        if line == f"## {heading}":
            start = index
            break
    if start is None:
        return None
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].startswith("## "):
            end = index
            break
    return start, end


def _drop(body: str, heading: str) -> str:
    span = _span(body, heading)
    assert span is not None, heading
    start, end = span
    lines = body.splitlines()
    return "\n".join(lines[:start] + lines[end:])


def _replace(body: str, heading: str, content: str) -> str:
    span = _span(body, heading)
    assert span is not None, heading
    start, end = span
    lines = body.splitlines()
    head, tail = lines[:start], lines[end:]
    middle = [f"## {heading}", "", *content.splitlines()]
    return "\n".join([*head, *middle, "", *tail])


def test_filled_body_passes() -> None:
    assert _problems(GOOD) == []


def test_missing_required_section_is_refused() -> None:
    for heading in REQUIRED:
        assert heading in _sections(_problems(_drop(GOOD, heading))), heading


def test_empty_required_section_is_refused() -> None:
    for heading in REQUIRED:
        assert heading in _sections(_problems(_replace(GOOD, heading, ""))), heading


def test_html_comments_are_not_content() -> None:
    body = _replace(GOOD, "What changed", "<!-- describe the change here -->")
    assert "What changed" in _sections(_problems(body))


def test_intent_requires_an_issue_reference() -> None:
    body = _replace(GOOD, "Intent", "Add a PR body gate.")
    assert "Intent" in _sections(_problems(body))
    linked = _replace(GOOD, "Intent", "Add a PR body gate. Closes #701")
    assert "Intent" not in _sections(_problems(linked))


def test_placeholder_table_rows_do_not_count() -> None:
    recap = _replace(
        GOOD,
        "System recap",
        "| Building block | Grade | What it does here |\n"
        "| --- | --- | --- |\n"
        "| | composes / extends / adds | |",
    )
    assert "System recap" in _sections(_problems(recap))
    verification = _replace(
        GOOD,
        "Verification",
        "| Command | Result |\n| --- | --- |\n| `uv run pytest` | N/A |",
    )
    assert "Verification" in _sections(_problems(verification))


def test_cleanup_needs_exactly_one_option() -> None:
    two = _replace(
        GOOD,
        "Cleanup",
        "- [x] Nothing left over.\n- [x] Removed in this change:\n- [ ] Left for later:",
    )
    assert "Cleanup" in _sections(_problems(two))
    none = _replace(
        GOOD,
        "Cleanup",
        "- [ ] Nothing left over.\n- [ ] Removed in this change:\n- [ ] Left for later:",
    )
    assert "Cleanup" in _sections(_problems(none))


def test_left_for_later_needs_its_tracking_issue() -> None:
    unlinked = _replace(
        GOOD,
        "Cleanup",
        "- [ ] Nothing left over.\n- [ ] Removed in this change:\n- [x] Left for later: delete it",
    )
    assert "Cleanup" in _sections(_problems(unlinked))
    linked = _replace(
        GOOD,
        "Cleanup",
        "- [ ] Nothing left over.\n- [ ] Removed in this change:\n"
        "- [x] Left for later: delete it (#702)",
    )
    assert "Cleanup" not in _sections(_problems(linked))


def test_sdk_section_is_required_only_when_the_submodule_changed() -> None:
    assert "SDK pointer" in _sections(_problems(GOOD, changed=("packages/sdk",)))
    assert "SDK pointer" in _sections(_problems(GOOD, changed=("packages/sdk/src/x.py",)))
    assert "SDK pointer" not in _sections(_problems(GOOD, changed=("src/benchweave/api.py",)))


def test_stack_base_is_required_only_when_targeting_a_non_default_branch() -> None:
    assert "Stack base" in _sections(_problems(GOOD, base_ref="feat/parent"))
    assert "Stack base" not in _sections(_problems(GOOD, base_ref="main"))
    stacked = _replace(GOOD, STACK_HEADING, "Stacked on `feat/parent`.")
    assert "Stack base" not in _sections(_problems(stacked, base_ref="feat/parent"))


def test_a_heading_inside_a_fence_does_not_open_a_section() -> None:
    body = _drop(GOOD, "Intent")
    body = _replace(
        body,
        "What changed",
        "A change.\n\n```markdown\n## Intent\n\nCloses #9\n```",
    )
    assert "Intent" in _sections(_problems(body))


def test_conditional_headings_match_by_prefix() -> None:
    body = _replace(
        GOOD,
        SDK_HEADING,
        "- [x] SDK PR opened first: #703\n"
        "- [x] Pointer and pin advanced in one commit\n"
        "- [x] Standards check passed",
    )
    body = body.replace(f"## {SDK_HEADING}", "## SDK pointer", 1)
    assert "SDK pointer" not in _sections(_problems(body, changed=("packages/sdk",)))


def test_template_headings_match_the_checker() -> None:
    sections = _module().split_sections(TEMPLATE.read_text(encoding="utf-8"))
    for rule in _module().RULES:
        if rule.prefix:
            assert any(name.startswith(rule.heading) for name in sections), rule.key
        else:
            assert rule.heading in sections, rule.key


def test_the_unfilled_template_fails_every_required_section() -> None:
    problems = _problems(TEMPLATE.read_text(encoding="utf-8"))
    assert _sections(problems) == set(REQUIRED)


def test_exit_contract(tmp_path: Path) -> None:
    module = _module()
    body = tmp_path / "body.md"
    body.write_text(GOOD, encoding="utf-8")
    assert module.main(["--body-file", str(body)]) == 0
    body.write_text("# nothing", encoding="utf-8")
    assert module.main(["--body-file", str(body)]) == 1
    assert module.main(["--body-file", str(tmp_path / "missing.md")]) == 2
    changed = tmp_path / "changed.txt"
    changed.write_text("src/benchweave/api.py\n", encoding="utf-8")
    body.write_text(GOOD, encoding="utf-8")
    assert module.main(["--body-file", str(body), "--changed-files", str(changed)]) == 0
    assert (
        module.main(["--body-file", str(body), "--changed-files", str(tmp_path / "missing.txt")])
        == 2
    )
