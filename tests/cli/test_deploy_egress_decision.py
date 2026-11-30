# tests/cli/test_deploy_egress_decision.py
"""Slice 6 (issue #228) CR-47: the egress decision in the deploy permissions record.

The deploy set deliberately omits an address allowlist — only address
FAMILIES are fenced (``RestrictAddressFamilies=``). The standing rationale
for that omission (``loopback bind + the AF fence already constrain the
surface``) constrains BIND surfaces, not OUTBOUND connections: a plugin
running in-process can open outbound connections to any address under the
allowed families.

The decision (PRD §9 Q18): operator deploy configuration owns the eventual
address allowlist, the CR-45 publisher capability declaration is the
discovery input, and until legitimate endpoints are nameable the risk is
ACCEPTED and recorded explicitly for plugin-originated outbound traffic.

Acceptance F7: the record names the affected traffic, the accepted risk,
the allowlist owner and the discovery input. KILL: the standing rationale
left unqualified.

author: Stephen Eaton
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RECORD = REPO / "deploy" / "PERMISSIONS-REVIEW.md"

#: The heading of the record's egress decision section.
DECISION_HEADING = "## 8. Egress decision"
#: The withdrawn claim, verbatim — it may appear ONLY where it is withdrawn.
WITHDRAWN = "already constrain the surface"


def _plain(text: str) -> str:
    """Markdown emphasis stripped, whitespace collapsed, lowercased.

    Both normalisations are load-bearing: ``**`` splits a phrase pin
    (``address **families**``), and the record is hard-wrapped, so a claim
    that spans a line break ("... already\\nconstrain the surface") is
    invisible to a plain substring search.
    """
    return re.sub(r"\s+", " ", re.sub(r"[*`]", "", text)).lower()


def _record() -> str:
    return RECORD.read_text(encoding="utf-8")


def _decision_section(text: str) -> str:
    """The decision section's body: from its heading to the next ``## `` or the end."""
    match = re.search(rf"^{re.escape(DECISION_HEADING)}.*?\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match is not None, f"{RECORD.name} carries no {DECISION_HEADING!r} section"
    return match.group(1)


def _omitted_paragraph(text: str) -> str:
    """§4's "deliberately omitted" list — where the rationale used to stand."""
    assert "Deliberately **omitted**" in text, "the omitted-directive list moved"
    return text.split("Deliberately **omitted**", 1)[1].split("## 5.", 1)[0]


def test_record_states_the_egress_decision_with_its_denominator() -> None:
    """F7: affected traffic, the decision, the allowlist owner, the discovery input."""
    section = _plain(_decision_section(_record()))
    # The affected traffic: plugin-originated OUTBOUND connections.
    assert "plugin-originated outbound connections" in section
    # The decision: an accepted risk, stated as such.
    assert "accepted risk" in section
    # The allowlist owner (Q18): operator deploy configuration.
    assert "allowlist owner: operator deploy configuration" in section
    # The discovery input (Q18): the CR-45 publisher capability declaration.
    assert "discovery input: the cr-45 publisher capability declaration" in section


def test_decision_states_what_the_family_fence_does_and_does_not_bound() -> None:
    """The decision says families are fenced and outbound connections are not."""
    section = _plain(_decision_section(_record()))
    assert "fences address families" in section
    assert "outbound" in section
    # The correction is explicit: bind surfaces are bounded, outbound is not.
    assert "bind" in section and "not outbound" in section


def test_standing_rationale_is_withdrawn_where_it_used_to_stand() -> None:
    """F7's KILL direction: the rationale no longer stands in the omitted list.

    §4 used to justify the omission with the unqualified claim. It must now
    carry neither the claim nor its substance, and must point at the
    decision. The withdrawn wording may survive ONLY inside the decision
    section, where it is quoted in order to be withdrawn.
    """
    text = _record()
    omitted = _plain(_omitted_paragraph(text))
    assert WITHDRAWN not in omitted, (
        "the standing egress rationale is left unqualified — it constrains bind "
        "surfaces, not outbound connections (CR-47)"
    )
    # The omitted list still names the directive and now routes to the decision.
    assert "ipaddressallow" in omitted
    assert "accepted risk" in omitted
    assert "egress decision" in omitted

    # The withdrawn wording survives ONLY inside the decision section, quoted
    # and withdrawn in one breath — nowhere else in the record.
    decision = _decision_section(text)
    outside = _plain(text.replace(decision, ""))
    assert WITHDRAWN not in outside
    if WITHDRAWN in _plain(decision):
        assert "withdrawn" in _plain(decision)


def test_operator_guide_points_at_the_egress_decision() -> None:
    """Operator-visible behavior (obligation 4): the guide names the decision."""
    guide = _plain((REPO / "docs" / "operator-guide.md").read_text(encoding="utf-8"))
    assert "permissions-review.md" in guide
    assert "outbound plugin traffic" in guide
    # The operator-facing statement carries the same decision, not a softer one.
    assert "accepted risk" in guide
    assert "address allowlist" in guide
