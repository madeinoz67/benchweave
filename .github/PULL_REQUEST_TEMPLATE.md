<!--
BenchWeave pull request template.

Fill every applicable section. This template is the rubric the change is graded
against, not a form to skip. CI grades it (`pr-template`): when the pull request
is ready for review, a required section that is missing or empty reds the check.

This repository is public: measure on real benches, never name them (CLAUDE.md §4).
Do not add "Generated with Claude" or Anthropic attribution.
-->

## Intent

<!-- One or two sentences: what this change is for, before any description of what it
     does. Link the tracker issue — every PR references one, and a work closes its issue
     when its last PR merges. Link the increment's design record when there is one. -->

Closes #

## What changed

<!-- What a reviewer will see in the diff, in plain terms. -->

## System recap

<!-- Name each building block this change touches (docs/internal/architecture-map.md) and
     grade it with exactly one of: composes, extends, adds. "Adds" needs the precedent
     check from CLAUDE.md principle 9. Write None. when no building block is touched. -->

| Building block | Grade | What it does here |
| --- | --- | --- |
| | composes / extends / adds | |

## Principles check

<!-- Which hard invariants (docs/internal/invariants.md) and CLAUDE.md principles this
     change touches, and how it satisfies them. Name the lint, test or CI job that enforces
     each one a machine can check. Write None. when none apply. -->

## Verification

<!-- Command and its result — not a claim that it works; "N/A" and "TODO" do not count.
     Read exit codes, not a filtered summary line; mypy results come from a fresh cache
     (CLAUDE.md §3.2). -->

| Command | Result |
| --- | --- |
| `uv run ruff check .` | |
| `uv run mypy` (fresh cache) | |
| `uv run pytest ...` | |
| `make check-sdk-standards` (only if `packages/sdk` or the standards bundle is touched) | |

## Reversibility

<!-- One-way or two-way door? If the change cannot be undone, say what cannot be undone
     and how it is backed out. -->

## Cleanup

<!-- Tick exactly one. "Left for later" needs the issue that tracks the follow-up. -->

- [ ] Nothing left over.
- [ ] Removed in this change: <!-- what -->
- [ ] Left for later: <!-- what, and the issue that tracks it -->

## Deferrals, decisions and reviewer notes

<!-- What was deliberately not done, each with its open issue (create one at PR-open time
     if absent — orphan deferrals block merge, #69); decisions made without the requester;
     anything non-obvious for the reviewer. Write None. when there is nothing to record. -->

## SDK pointer (only if `packages/sdk` changed)

<!-- Required when the changed files include packages/sdk. Tick every step. -->

- [ ] SDK commit pushed and its PR opened first: <!-- link -->
- [ ] Submodule gitlink and `.gitmodules` pin advanced in the same commit (issue #408)
- [ ] `make check-sdk-standards` passed

## Stack base (only for PR stacks)

<!-- Required when this PR targets a branch other than the default branch. Name the
     predecessor. Retarget the base to `main` as the predecessor lands (#69). -->
