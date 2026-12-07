"""The bot PR autofill: Dependabot bodies fail the template gate by design
(issue #743), so the fill writes the eight sections with honest bump facts and
refuses, fail closed, wherever a section cannot be filled honestly.

The contract under test has three teeth: the rendered body passes the REAL
checker (``pr_template.validate``) for the shapes Dependabot actually opens;
nothing the parser could not extract is invented; and no untrusted content
from the Dependabot body rides into the fill except sanitised upstream links.
"""

from __future__ import annotations

import functools
import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "bot_pr_autofill.py"

TITLE_PIP = "chore(deps): bump fastmcp from 4.2.5 to 4.2.6"
FILES_PIP = ("pyproject.toml", "uv.lock")
BODY_PIP = """\
Bumps [fastmcp](https://github.com/PrefectHQ/fastmcp) from 4.2.5 to 4.2.6.
<details>
<summary>Release notes</summary>
<p><em>Sourced from
<a href="https://github.com/PrefectHQ/fastmcp/releases">fastmcp's releases</a>.</em></p>
<blockquote>
<h2>v4.2.6: Turn of Events</h2>
</blockquote>
</details>
<details>
<summary>Commits</summary>
<ul>
<li>See full diff in
<a href="https://github.com/PrefectHQ/fastmcp/compare/4.2.5...4.2.6">compare view</a></li>
</ul>
</details>
<br />
"""

TITLE_ACTIONS = "chore(deps): bump astral-sh/setup-uv from 10.4.0 to 10.4.1"
FILES_ACTIONS = (
    ".github/workflows/ci.yml",
    ".github/workflows/device-plugins.yml",
    ".github/workflows/package.yml",
)
BODY_ACTIONS = """\
Bumps [astral-sh/setup-uv](https://github.com/astral-sh/setup-uv) from 10.4.0 to 10.4.1.
<details>
<summary>Release notes</summary>
<p><em>Sourced from
<a href="https://github.com/astral-sh/setup-uv/releases">astral-sh/setup-uv's releases</a>.</em></p>
</details>
<details>
<summary>Commits</summary>
<ul>
<li>See full diff in
<a href="https://github.com/astral-sh/setup-uv/compare/1db35dd...2a39bcf">compare view</a></li>
</ul>
</details>
"""

TITLE_GROUP = "chore(deps): bump the python group with 3 updates"
BODY_GROUP = """\
Bumps the python group with 3 updates:

| Package | From | To |
| --- | --- | --- |
| `httpx` | `0.28.1` | `0.29.0` |
| `uvicorn` | `0.54.0` | `0.55.0` |
| `fastmcp` | `4.2.5` | `4.2.6` |
"""


@functools.lru_cache(maxsize=1)
def _module() -> Any:
    spec = importlib.util.spec_from_file_location("bot_pr_autofill_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered before exec so the dataclass machinery can resolve string
    # annotations through sys.modules (importlib documented requirement).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _render(
    title: str = TITLE_PIP,
    body: str = BODY_PIP,
    changed: tuple[str, ...] = FILES_PIP,
    issue: int = 751,
    mode: str = "closes",
) -> str:
    bump = _module().parse_bump(title, body)
    return str(_module().render(bump, changed, issue, mode, "passed self-check"))


def _validate(body: str, changed: tuple[str, ...] = FILES_PIP) -> list[Any]:
    return list(
        _module().validate_fill(body, changed_files=changed, base_ref="main", default_ref="main")
    )


def _section(body: str, heading: str) -> str:
    lines = body.splitlines()
    start = lines.index(f"## {heading}")
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].startswith("## "):
            end = index
            break
    return "\n".join(lines[start + 1 : end]).strip()


def test_pip_fill_passes_the_real_checker() -> None:
    assert _validate(_render()) == []


def test_actions_fill_passes_the_real_checker() -> None:
    body = _render(title=TITLE_ACTIONS, body=BODY_ACTIONS, changed=FILES_ACTIONS)
    assert _validate(body, FILES_ACTIONS) == []


def test_group_fill_passes_the_real_checker() -> None:
    body = _render(title=TITLE_GROUP, body=BODY_GROUP)
    assert _validate(body) == []


def test_reference_mode_passes_the_real_checker() -> None:
    assert _validate(_render(mode="ref")) == []


def test_all_eight_headings_present() -> None:
    body = _render()
    for heading in (
        "Intent",
        "What changed",
        "System recap",
        "Principles check",
        "Verification",
        "Reversibility",
        "Cleanup",
        "Deferrals, decisions and reviewer notes",
    ):
        assert f"## {heading}" in body.splitlines()


def test_intent_carries_the_issue_reference() -> None:
    assert "Closes #751" in _section(_render(), "Intent")
    assert "Tracked under #743" in _section(_render(mode="ref", issue=743), "Intent")


def test_parsed_bump_names_dep_and_versions() -> None:
    body = _render()
    what = _section(body, "What changed")
    assert "`fastmcp`" in what
    assert "`4.2.5`" in what and "`4.2.6`" in what
    assert "uv.lock" in what


def test_upstream_links_carried_as_https() -> None:
    what = _section(_render(), "What changed")
    assert "https://github.com/PrefectHQ/fastmcp/releases" in what
    assert "https://github.com/PrefectHQ/fastmcp/compare/4.2.5...4.2.6" in what


def test_unparsed_title_does_not_invent_versions() -> None:
    body = _render(title=TITLE_GROUP, body=BODY_GROUP)
    intent = _section(body, "Intent")
    assert "could not be parsed" in intent
    what = _section(body, "What changed")
    assert "0.28.1" not in what and "0.29.0" not in what
    reversibility = _section(body, "Reversibility")
    assert "None" not in reversibility


def test_unparsed_versions_fall_back_to_body_line() -> None:
    body = _render(title="chore(deps-dev): update dependencies", body=BODY_PIP)
    what = _section(body, "What changed")
    assert "`4.2.5`" in what and "`4.2.6`" in what


def test_non_http_links_are_dropped() -> None:
    hostile = BODY_PIP + "\n[bad one](javascript:alert(1)) and [worse](data:text/html,x)\n"
    rendered = _render(body=hostile)
    assert "javascript:" not in rendered
    assert "data:text/html" not in rendered


def test_untrusted_body_content_does_not_ride_into_the_fill() -> None:
    hostile = (
        BODY_PIP
        + "\n## Verification\n| Command | Result |\n| --- | --- |\n| `evil` | yes |\n"
        + "\n- [x] Left for later: fake\n- [x] another tick\n"
    )
    body = _render(body=hostile)
    assert "evil" not in body
    assert "fake" not in body
    assert _validate(body) == []


def test_cleanup_ticks_exactly_one_option() -> None:
    cleanup = _section(_render(), "Cleanup")
    assert cleanup.count("[x]") == 1
    assert "- [x] Nothing left over." in cleanup


def test_system_recap_is_a_plain_none() -> None:
    assert _section(_render(), "System recap") == "None."


def test_verification_records_the_self_check_and_asserts_nothing_else() -> None:
    table = _section(_render(), "Verification")
    assert "pr_template.py" in table
    assert "passed self-check" in table
    assert "Checks tab" in table
    assert "not asserted" in table


def test_refuses_when_sdk_pointer_would_be_required(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    title = tmp_path / "title.txt"
    body = tmp_path / "body.md"
    files = tmp_path / "files.txt"
    out = tmp_path / "filled.md"
    title.write_text(TITLE_PIP, encoding="utf-8")
    body.write_text(BODY_PIP, encoding="utf-8")
    files.write_text("packages/sdk\npyproject.toml\n", encoding="utf-8")
    code = _module().main(
        [
            "--title-file",
            str(title),
            "--body-file",
            str(body),
            "--changed-files",
            str(files),
            "--issue",
            "751",
            "--out",
            str(out),
        ]
    )
    assert code == 1
    assert not out.exists()
    assert "SDK pointer" in capsys.readouterr().err


def test_refuses_when_stacked_base(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    title = tmp_path / "title.txt"
    body = tmp_path / "body.md"
    out = tmp_path / "filled.md"
    title.write_text(TITLE_PIP, encoding="utf-8")
    body.write_text(BODY_PIP, encoding="utf-8")
    code = _module().main(
        [
            "--title-file",
            str(title),
            "--body-file",
            str(body),
            "--base-ref",
            "release/1.2",
            "--issue",
            "751",
            "--out",
            str(out),
        ]
    )
    assert code == 1
    assert not out.exists()
    assert "Stack base" in capsys.readouterr().err


def test_skip_if_filled_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    title = tmp_path / "title.txt"
    body = tmp_path / "body.md"
    out = tmp_path / "filled.md"
    title.write_text(TITLE_PIP, encoding="utf-8")
    body.write_text("## Intent\n\nAlready filled by a human. Closes #1.\n", encoding="utf-8")
    code = _module().main(
        [
            "--title-file",
            str(title),
            "--body-file",
            str(body),
            "--issue",
            "751",
            "--skip-if-filled",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    assert not out.exists()
    assert "already" in capsys.readouterr().out


def test_unreadable_input_exits_two(tmp_path: Path) -> None:
    code = _module().main(
        [
            "--title-file",
            str(tmp_path / "absent-title.txt"),
            "--body-file",
            str(tmp_path / "absent-body.md"),
            "--issue",
            "751",
            "--out",
            str(tmp_path / "filled.md"),
        ]
    )
    assert code == 2


def test_written_fill_passes_the_checker_end_to_end(tmp_path: Path) -> None:
    title = tmp_path / "title.txt"
    body = tmp_path / "body.md"
    files = tmp_path / "files.txt"
    out = tmp_path / "filled.md"
    title.write_text(TITLE_ACTIONS, encoding="utf-8")
    body.write_text(BODY_ACTIONS, encoding="utf-8")
    files.write_text("\n".join(FILES_ACTIONS) + "\n", encoding="utf-8")
    code = _module().main(
        [
            "--title-file",
            str(title),
            "--body-file",
            str(body),
            "--changed-files",
            str(files),
            "--issue",
            "743",
            "--issue-mode",
            "ref",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    assert out.exists()
    rendered = out.read_text(encoding="utf-8")
    assert _validate(rendered, FILES_ACTIONS) == []
    assert "0 problems" in rendered
