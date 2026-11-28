"""The class-reference family schemas are closed, local and versioned.

Landing 1 of the class-reference program (design record
``.claude/deep-review/2026-10-14-classref-logic-analyser-design.md``); the
L5 widening rides design record
``.claude/deep-review/2026-10-16-classref-l5-plugin-ui-0-4-0-design.md``.
The family's ACTIVE version ``plugin-ui-class-reference/0.6.0`` ships four
machine schemas (``class-reference``, ``layout``, ``composed-action-class``
and the ``composed-member-declaration`` (arrived 0.5.0), which this module's own arms
load) and EIGHT class references — the founding ``class-logic_analyser.json``
(re-stamped, zero content change), the L11 ``class-dc_psu.json`` (the first
scalar/readings-shaped class; design record
``.claude/deep-review/2026-10-18-classref-l11-dc-psu-design.md``), the L12
``class-dmm.json`` (the observation-pure class; design record
``.claude/deep-review/2026-10-19-classref-l12-dmm-design.md`` — the F4
settlement rides the same record: ``series`` is REQUIRED on ``time_series``
plots), and the L13-L17 classes. The 0.1.0, 0.2.0, 0.4.0 and 0.5.0 predecessors stay
digest-frozen — the retained-freeze arms below assert them. Every schema rule
carries a valid and an invalid case; the reference-content tests pin the D2
structure-not-data discipline and the D12a extension-seam namespace at the
corpus level (the expansion-side A-rules are Landing 2).
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "standards/plugin-ui-class-reference/0.6.0"
REFERENCE = DIRECTORY / "class-logic_analyser.json"
REFERENCE_PSU = DIRECTORY / "class-dc_psu.json"
REFERENCE_DMM = DIRECTORY / "class-dmm.json"
CLASS_REF_ID = (
    "https://benchweave.dev/contracts/plugin-ui-class-reference/0.6.0/class-reference.schema.json"
)
LAYOUT_ID = "https://benchweave.dev/contracts/plugin-ui-class-reference/0.6.0/layout.schema.json"
LAYOUT_REF = f"{LAYOUT_ID}#/$defs/layout_page"
# The plugin-ui manifest schema whose extensions seam carries the layout
# block (D12a): the namespace key must match its patternProperties grammar.
UI_MANIFEST = ROOT / "standards/plugin-ui/0.4.0/ui-manifest.schema.json"

# The class's actions per the OTDP 0.2.3 catalogue (the profile row the
# reference binds); the reference's action URNs must all exist there.
OTDP_CATALOG = ROOT / "standards/otdp/0.2.4/device-profile-catalog.json"


def schemas() -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for name in ("class-reference", "layout"):
        path = DIRECTORY / f"{name}.schema.json"
        assert path.is_file(), f"Missing {name} schema"
        schema = json.loads(path.read_bytes())
        Draft202012Validator.check_schema(schema)
        result[name] = schema
    return result


def reference_validator() -> Draft202012Validator:
    documents = schemas()
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in documents.values()
    )
    return Draft202012Validator(documents["class-reference"], registry=registry)


def layout_validator() -> Draft202012Validator:
    return Draft202012Validator(schemas()["layout"])


def minimal_layout_page() -> dict[str, Any]:
    return {
        "page_id": "capture",
        "sections": [
            {
                "id": "run",
                "surface": "raised",
                "children": [{"binding_id": "arm", "kind": "button"}],
            }
        ],
    }


def minimal_reference(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "contract_version": "0.6.0",
        "profile_id": "otdp.logic_analyser/1.0.0",
        "title": "Class reference",
        "targets": {"plugin_ui": ">=0.3.1"},
        "slots": {
            "lanes": {"kind": "channels", "where_role": "digital_input"},
            "arm": {
                "kind": "procedure",
                "action": "otdp.logic_analyser.arm/1.0.0",
            },
        },
        "pages": [
            {
                "id": "capture",
                "title": "Capture",
                "kind": "dataset",
                "binding_slots": ["lanes"],
            }
        ],
        "layouts": [minimal_layout_page()],
        "expect": {"components": {}, "controls": {}, "forbid": []},
        "cannot_derive": [],
    }
    document.update(overrides)
    return document


# --- the schemas themselves -----------------------------------------------------


def test_all_family_schemas_are_valid_and_versioned() -> None:
    for name, schema in schemas().items():
        expected = (
            f"https://benchweave.dev/contracts/plugin-ui-class-reference/0.6.0/{name}.schema.json"
        )
        assert schema["$id"] == expected


def test_minimal_reference_validates() -> None:
    assert reference_validator().is_valid(minimal_reference())


# --- class-reference.schema.json rules ------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        "contract_version",
        "profile_id",
        "title",
        "targets",
        "slots",
        "pages",
        "expect",
        "cannot_derive",
    ],
)
def test_reference_rejects_missing_required_field(field: str) -> None:

    document = minimal_reference()
    del document[field]
    assert not reference_validator().is_valid(document)


def test_contract_version_is_pinned() -> None:
    assert not reference_validator().is_valid(minimal_reference(contract_version="0.1.0"))


@pytest.mark.parametrize(
    ("profile_id", "valid"),
    [
        ("otdp.logic_analyser/1.0.0", True),
        ("otdp.dc_psu/1.0.0", True),
        ("logic_analyser/1.0.0", False),
        ("otdp.logic-analyser/1.0.0", False),
        ("otdp.logic_analyser/1.0", False),
    ],
    ids=["class", "other-class", "no-prefix", "hyphen", "two-part-version"],
)
def test_profile_id_pattern(profile_id: str, valid: bool) -> None:
    assert reference_validator().is_valid(minimal_reference(profile_id=profile_id)) == valid


@pytest.mark.parametrize(
    ("target", "valid"),
    [(">=0.3.1", True), (">0.3.1", True), ("0.3.1", False), ("latest", False), (">=zero", False)],
    ids=["range", "gt", "bare-invalid", "word", "non-numeric"],
)
def test_plugin_ui_target_pattern(target: str, valid: bool) -> None:
    document = minimal_reference(targets={"plugin_ui": target})
    assert reference_validator().is_valid(document) == valid


def test_slot_kinds_are_closed() -> None:
    document = minimal_reference(
        slots={
            "lanes": {"kind": "channels", "where_role": "digital_input"},
            "capture": {
                "kind": "dataset",
                "action": "otdp.logic_analyser.fetch/1.0.0",
                "schema_source": "output_measurement",
            },
            "configure": {
                "kind": "configuration",
                "action": "otdp.logic_analyser.configure/1.0.0",
                "schema_source": "input_schema",
            },
            "arm": {
                "kind": "procedure",
                "action": "otdp.logic_analyser.arm/1.0.0",
            },
            "vendor_actions": {"kind": "vendor_actions"},
        }
    )
    assert reference_validator().is_valid(document)
    document["slots"]["arm"]["kind"] = "envelope"
    assert not reference_validator().is_valid(document)


@pytest.mark.parametrize(
    "action",
    [
        "otdp.logic_analyser.arm/1.0.0",
        "otdp.logic_analyser.decode_annotated/1.0.0",
    ],
)
def test_action_urn_pattern_accepts_class_actions(action: str) -> None:
    document = minimal_reference(slots={"arm": {"kind": "procedure", "action": action}})
    assert reference_validator().is_valid(document)


@pytest.mark.parametrize(
    "action",
    [
        "com.veridian-labs.auto-threshold/1.0.0",
        "otdp.logic_analyser.arm/1.0",
        "urn:otdp:action:logic_analyser.arm:1.0.0:input",
    ],
    ids=["vendor-urn", "short-version", "measurement-id"],
)
def test_action_urn_pattern_refuses_non_class_urns(action: str) -> None:
    document = minimal_reference(slots={"arm": {"kind": "procedure", "action": action}})
    assert not reference_validator().is_valid(document)


def test_action_slot_requires_its_action() -> None:
    document = minimal_reference(slots={"arm": {"kind": "procedure"}})
    assert not reference_validator().is_valid(document)


@pytest.mark.parametrize(
    ("overrides", "label"),
    [
        ({"kind": "dashboard"}, "page-kind"),
        ({"binding_slots": 42}, "binding-slots-type"),
        (
            {
                "binding_slots": ["lanes"],
                "plot": {"kind": "waveform", "over_slot": "lanes"},
            },
            "plot-kind",
        ),
        (
            {
                "binding_slots": ["lanes"],
                "plot": {
                    "kind": "digital_lanes",
                    "over_slot": "lanes",
                    "group_size": 16,
                },
            },
            "group-size",
        ),
        (
            {
                "binding_slots": ["lanes"],
                "plot": {
                    "kind": "digital_lanes",
                    "over_slot": "lanes",
                    "group_label_pattern": "Lane{first}-{last}",
                },
            },
            "group-label-pattern",
        ),
        (
            {
                "binding_slots": ["lanes"],
                "plot": {
                    "kind": "digital_lanes",
                    "over_slot": "lanes",
                    "group_radix": "octal",
                },
            },
            "group-radix",
        ),
    ],
    ids=[
        "page-kind",
        "binding-slots-type",
        "plot-kind",
        "group-size",
        "group-label-pattern",
        "group-radix",
    ],
)
def test_page_rules_refuse_malformed_pages(overrides: dict[str, Any], label: str) -> None:
    document = minimal_reference()
    page: dict[str, Any] = {
        "id": "capture",
        "title": "Capture",
        "kind": "dataset",
        "binding_slots": ["lanes"],
    }
    page.update(overrides)
    document["pages"] = [page]
    assert not reference_validator().is_valid(document)


def test_vendor_features_is_boolean() -> None:
    document = minimal_reference()
    document["pages"].append(
        {
            "id": "device-features",
            "title": "Device features",
            "kind": "configuration",
            "binding_slots": ["vendor_actions"],
            "vendor_features": "yes",
        }
    )
    assert not reference_validator().is_valid(document)


def test_expect_controls_are_a_closed_enum() -> None:
    document = minimal_reference(
        expect={
            "components": {},
            "controls": {"otdp.logic_analyser.arm/1.0.0": "toggle"},
            "forbid": [],
        }
    )
    assert not reference_validator().is_valid(document)


@pytest.mark.parametrize(
    "components",
    [
        {"digital-lanes": {"count": True}},
        {"digital-lanes": {"count": "1", "attribute": "data-bw-lane-kind"}},
    ],
    ids=["count-boolean", "attribute-scalar"],
)
def test_component_expect_rules(components: dict[str, Any]) -> None:
    document = minimal_reference(expect={"components": components})
    assert not reference_validator().is_valid(document)


def test_forbid_items_are_strings() -> None:
    document = minimal_reference(
        expect={"components": {}, "controls": {}, "forbid": [{"wrap": True}]}
    )
    assert not reference_validator().is_valid(document)


def test_cannot_derive_rows_are_closed_world() -> None:
    row: dict[str, Any] = {
        "id": "thresholds",
        "aspect": "safe threshold_v range",
        "reason": "qualification is per bench",
        "author_action": "constrain the settings schema on the descriptor",
    }
    assert reference_validator().is_valid(minimal_reference(cannot_derive=[row]))
    missing = {key: value for key, value in row.items() if key != "author_action"}
    assert not reference_validator().is_valid(minimal_reference(cannot_derive=[missing]))
    extra = dict(row)
    extra["default"] = "[0, 5]"
    assert not reference_validator().is_valid(minimal_reference(cannot_derive=[extra]))


def test_reference_is_closed_world_against_authored_data() -> None:
    """The D2 trap: an author reaching for a data field must fail at the
    schema, not silently carry a value the expander cannot derive."""
    document = minimal_reference()
    document["threshold_v_range"] = [0, 5]
    assert not reference_validator().is_valid(document)


def test_the_vocabulary_has_no_data_bearing_fields() -> None:
    """D2 structural: no property anywhere in the reference vocabulary may
    carry a default, value, unit or numeric bound (JSON-Schema keywords that
    are part of the machinery itself are not property names here)."""
    forbidden = {
        "default",
        "value",
        "unit",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "step",
        "threshold",
    }
    schema = schemas()["class-reference"]

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            properties = node.get("properties")
            if isinstance(properties, dict):
                for name in properties:
                    assert name not in forbidden, f"data-bearing field: {name}"
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(schema)


# --- layouts (the cross-schema ref into the layout vocabulary) ------------------


def test_reference_layouts_ride_the_layout_vocabulary() -> None:
    assert reference_validator().is_valid(minimal_reference())


def test_reference_layouts_refuse_a_deep_block() -> None:
    layout_page = minimal_layout_page()
    layout_page["sections"][0]["children"] = [
        {
            "id": "outer",
            "surface": "raised",
            "children": [
                {
                    "id": "middle",
                    "surface": "raised",
                    "children": [
                        {
                            "id": "inner",
                            "surface": "raised",
                            "children": [
                                {
                                    "id": "beyond",
                                    "surface": "raised",
                                    "children": [{"binding_id": "arm", "kind": "button"}],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    ]
    document = minimal_reference(layouts=[layout_page])
    assert not reference_validator().is_valid(document)


# --- the committed reference ----------------------------------------------------


def test_the_committed_reference_validates() -> None:
    assert REFERENCE.is_file(), f"Missing {REFERENCE.name}"
    document = json.loads(REFERENCE.read_bytes())
    assert document["profile_id"] == "otdp.logic_analyser/1.0.0"
    assert reference_validator().is_valid(document)


def test_the_reference_binds_the_catalogued_class_actions() -> None:
    """Every action the reference names must exist in the OTDP catalogue's
    logic_analyser row, and every required action must be bound."""
    document = json.loads(REFERENCE.read_bytes())
    catalog = json.loads(OTDP_CATALOG.read_bytes())
    profile = next(p for p in catalog["profiles"] if p["id"] == document["profile_id"])
    bound = {slot["action"] for slot in document["slots"].values() if "action" in slot}
    assert bound <= set(catalog["actions"])
    assert set(profile["required_actions"]) <= bound


def test_reference_numbers_are_structural_only() -> None:
    """D2: the only numeric literals in the reference are the structural
    instantiations - group_size 8, the capture-page plot_index 0, and the
    layout grid spans (12, the vocabulary's own structural bound). The
    census covers string-encoded numerics too (lane 1 F4): pure-numeric
    strings carry only the count-arity literal "1" from the closed
    expression vocabulary; version strings like 0.3.1 and the URNs are not
    pure numerics and never were."""
    document = json.loads(REFERENCE.read_bytes())
    numbers: list[int | float] = []
    numeric_strings: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, bool):
            return
        if isinstance(node, (int, float)):
            numbers.append(node)
        elif isinstance(node, str):
            try:
                float(node)
            except ValueError:
                return
            numeric_strings.append(node)
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(document)
    assert set(numbers) == {0, 8, 12}
    assert set(numeric_strings) == {"1"}


def test_reference_layouts_carry_no_text_nodes() -> None:
    """D2: text nodes are author capability; the reference authors none."""
    document = json.loads(REFERENCE.read_bytes())

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "body" in node:
                pytest.fail("reference layout carries a text node")
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for layout_page in document.get("layouts", []):
        walk(layout_page)


def test_layout_extension_namespace_matches_the_plugin_ui_seam() -> None:
    """D12a: the layout block rides the plugin-ui 0.4.0 extensions seam; the
    namespace key must match the manifest schema's patternProperties."""
    schema = json.loads(UI_MANIFEST.read_bytes())
    patterns = [
        pattern.replace("\\", "")
        for pattern in schema["properties"]["extensions"]["patternProperties"]
    ]
    namespace = "plugin-ui-class-reference:layout"
    assert any(re.fullmatch(pattern, namespace) for pattern in patterns)


def test_controls_levels_match_the_class_ladder() -> None:
    """D14 class slice: configure is preset-mediated, arm is the staging
    pair, abort and trigger are bare buttons, decode's invocation carries a
    declared deviation; fetch has no control (the L4 dataset binding)."""
    document = json.loads(REFERENCE.read_bytes())
    controls = document["expect"]["controls"]
    assert controls == {
        "otdp.logic_analyser.configure/1.0.0": "preset",
        "otdp.logic_analyser.arm/1.0.0": "staging",
        "otdp.logic_analyser.abort/1.0.0": "button",
        "otdp.logic_analyser.trigger/1.0.0": "button",
        "otdp.logic_analyser.decode/1.0.0": "deviation",
    }


# --- layout.schema.json rules ---------------------------------------------------


def test_minimal_layout_document_validates() -> None:
    layout = {
        "contract_version": "0.6.0",
        "pages": [minimal_layout_page()],
    }
    assert layout_validator().is_valid(layout)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda doc: doc.update(contract_version="0.5.0"),
        lambda doc: doc.update(pages=[]),
        lambda doc: doc["pages"][0].pop("page_id"),
        lambda doc: doc["pages"][0].update(sections=[]),
    ],
    ids=["version", "empty-pages", "missing-page-id", "empty-sections"],
)
def test_layout_document_rules_refuse(mutate: Any) -> None:
    layout: dict[str, Any] = {
        "contract_version": "0.6.0",
        "pages": [minimal_layout_page()],
    }
    mutate(layout)
    assert not layout_validator().is_valid(layout)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda section: section.update(surface="floating"),
        lambda section: section.update(span=13),
        lambda section: section.update(span=0),
    ],
    ids=["surface", "span-over", "span-under"],
)
def test_section_rules_refuse(mutate: Any) -> None:
    layout: dict[str, Any] = {
        "contract_version": "0.6.0",
        "pages": [minimal_layout_page()],
    }
    mutate(layout["pages"][0]["sections"][0])
    assert not layout_validator().is_valid(layout)


def test_control_kinds_are_closed() -> None:
    layout: dict[str, Any] = {
        "contract_version": "0.6.0",
        "pages": [
            {
                "page_id": "capture",
                "sections": [
                    {
                        "id": "run",
                        "surface": "raised",
                        "children": [
                            {"binding_id": "arm", "kind": "slider"},
                        ],
                    }
                ],
            }
        ],
    }
    assert not layout_validator().is_valid(layout)


def test_text_body_is_bounded() -> None:
    body = "x" * 512
    layout: dict[str, Any] = {
        "contract_version": "0.6.0",
        "pages": [
            {
                "page_id": "capture",
                "sections": [{"id": "note", "surface": "raised", "children": [{"body": body}]}],
            }
        ],
    }
    assert layout_validator().is_valid(layout)
    layout["pages"][0]["sections"][0]["children"][0]["body"] = "x" * 513
    assert not layout_validator().is_valid(layout)


@pytest.mark.parametrize(
    "node",
    [
        {"binding_id": "capture", "kind": "gauge"},
        {"plot_index": "0"},
        {"binding_id": "!bad", "kind": "button"},
        {"binding_id": "arm", "kind": "button", "style": "color:red"},
    ],
    ids=["unknown-kind", "plot-index-string", "binding-id-grammar", "closed-world"],
)
def test_layout_nodes_are_closed_world(node: dict[str, Any]) -> None:
    layout: dict[str, Any] = {
        "contract_version": "0.6.0",
        "pages": [
            {
                "page_id": "capture",
                "sections": [{"id": "s", "surface": "raised", "children": [node]}],
            }
        ],
    }
    assert not layout_validator().is_valid(layout)


def test_depth_is_bounded_at_three() -> None:
    def node(section_id: str, children: list[dict[str, Any]]) -> dict[str, Any]:
        return {"id": section_id, "surface": "raised", "children": children}

    leaf = node("inner", [{"binding_id": "arm", "kind": "button"}])
    three_deep: dict[str, Any] = {
        "contract_version": "0.6.0",
        "pages": [{"page_id": "capture", "sections": [node("outer", [node("middle", [leaf])])]}],
    }
    assert layout_validator().is_valid(three_deep)
    beyond = node("inner", [node("beyond", [{"body": "x"}])])
    four_deep: dict[str, Any] = {
        "contract_version": "0.6.0",
        "pages": [{"page_id": "capture", "sections": [node("outer", [node("middle", [beyond])])]}],
    }
    assert not layout_validator().is_valid(four_deep)


# --- the 0.6.0 content-count cap removal (gateway issue #560) ---------------------
#
# The owner ruling — no cap or limit on vendor features — and the
# maintainer's widened reading of it: the schema shape-checks content, it
# does not count it. Every ceiling that counts device content goes in the
# one bump: the layout grammar's pages/sections/children arrays, the
# class reference's declaration and inventory arrays (pages, layouts,
# cannot_derive, slot host_supplied, binding_slots, expect.forbid,
# must_not_be_wrapped_by), and the composed side's declaration ceilings
# (members 64, claims 64, host_supplied 16 in composed-member-declaration;
# claims 64 in composed-action-class). The evidence: a device with 8
# vendor actions and 2 fields each derives 24 children and was refused;
# a six-class composition concatenates page templates and refuses the
# same way with zero vendor features involved. The cap predates the
# current SDK line (the 0.21.0-era schema refuses identically) — the
# composed-member injection is what started deriving real features onto
# the page. What STAYS (the record's §2.4): every minItems, the value
# bounds (span <=12, plot_index <=15, text <=512), the profiles singleton
# (exactly one row), and the plugin-ui-anchored lane/plot-series ceilings
# — data shape, not feature entries, and moving them is a separate
# plugin-ui train.
#
# Both directions read the two trees directly in one run: the ACTIVE tree
# (DIRECTORY, whatever version it is) must admit the over-cap document,
# and the digest-frozen 0.5.0 tree must keep refusing it — the retained
# version's refusal is frozen history (CON-7), never re-stamped. The
# document versions derive from each schema's own ``contract_version``
# const, so these arms are sweep-free at future bumps (obligation 18's
# closing clause: a new version-bearing literal is a defect — derive it
# instead).

FROZEN_050_LAYOUT = ROOT / "standards/plugin-ui-class-reference/0.5.0/layout.schema.json"


def _layout_validator_for(path: Path) -> Draft202012Validator:
    schema = json.loads(path.read_bytes())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _version_of(validator: Draft202012Validator) -> str:
    schema = validator.schema
    assert isinstance(schema, dict)
    const = schema["properties"]["contract_version"]["const"]
    return str(const)


def _button(index: int) -> dict[str, Any]:
    return {"binding_id": f"vendor-action-{index}", "kind": "button"}


def _over_ceiling_layout(children: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "pages": [
            {
                "page_id": "device-features",
                "sections": [
                    {
                        "id": "features",
                        "surface": "raised",
                        "children": children,
                    }
                ],
            }
        ]
    }


@pytest.mark.parametrize(
    "wrap",
    [
        pytest.param(lambda c: c, id="section"),
        pytest.param(
            lambda c: [
                {
                    "id": "nested",
                    "surface": "raised",
                    "children": c,
                }
            ],
            id="nested-section",
        ),
        pytest.param(
            lambda c: [
                {
                    "id": "nested",
                    "surface": "raised",
                    "children": [
                        {
                            "id": "deep",
                            "surface": "raised",
                            "children": c,
                        }
                    ],
                }
            ],
            id="deep-section",
        ),
    ],
)
def test_children_ceiling_is_gone_at_every_section_depth(
    wrap: Any,
) -> None:
    """RED against 0.5.0 (issue #560): 17 children at any of the three
    section depths validate under the ACTIVE schema and are refused by the
    frozen 0.5.0 schema — the same document, both trees, one run. 17 is
    one past the removed ceiling of 16, sized to the measured evidence
    (8 vendor actions x 2 fields each = 24 children)."""
    active = _layout_validator_for(DIRECTORY / "layout.schema.json")
    frozen = _layout_validator_for(FROZEN_050_LAYOUT)
    document = _over_ceiling_layout(wrap([_button(i) for i in range(17)]))
    document["contract_version"] = _version_of(active)
    assert active.is_valid(document), (
        "the active layout schema still refuses 17 children — the "
        "children ceiling removal (issue #560) is not in the active tree"
    )
    frozen_document = {**document, "contract_version": _version_of(frozen)}
    assert not frozen.is_valid(frozen_document), (
        "the frozen 0.5.0 schema admitted a document its children "
        "maxItems refuses — the retained tree moved"
    )


def test_page_and_sections_ceilings_are_gone() -> None:
    """The maintainer's widened ruling (issue #560): the cap removal
    reaches every ceiling that counts device content — a six-class
    composition concatenates page templates (2-3 pages per class across
    the eight class docs, and class-reference.schema.json allows 64 per
    class) and refuses at the same classref_layout_invalid site with
    zero vendor features involved. 17 pages and 17 sections per page
    validate under the ACTIVE schema and are refused by the frozen
    0.5.0 schema — both directions, the two trees, one run."""
    active = _layout_validator_for(DIRECTORY / "layout.schema.json")
    frozen = _layout_validator_for(FROZEN_050_LAYOUT)
    button = {"binding_id": "arm", "kind": "button"}
    section = {"id": "s", "surface": "raised", "children": [button]}
    seventeen_pages: dict[str, Any] = {
        "contract_version": _version_of(active),
        "pages": [{"page_id": f"p{i}", "sections": [dict(section)]} for i in range(17)],
    }
    assert active.is_valid(seventeen_pages), (
        "the active layout schema still refuses 17 pages — the pages "
        "ceiling removal (issue #560, the composition case) is not in "
        "the active tree"
    )
    assert not frozen.is_valid({**seventeen_pages, "contract_version": _version_of(frozen)}), (
        "the frozen 0.5.0 schema admitted 17 pages its maxItems refuses"
    )
    seventeen_sections: dict[str, Any] = {
        "contract_version": _version_of(active),
        "pages": [
            {
                "page_id": "p",
                "sections": [{**dict(section), "id": f"s{i}"} for i in range(17)],
            }
        ],
    }
    assert active.is_valid(seventeen_sections), (
        "the active layout schema still refuses 17 sections — the "
        "sections ceiling removal (issue #560) is not in the active tree"
    )
    assert not frozen.is_valid({**seventeen_sections, "contract_version": _version_of(frozen)}), (
        "the frozen 0.5.0 schema admitted 17 sections its maxItems refuses"
    )


def _frozen_reference_validator() -> Draft202012Validator:
    """The class-reference validator over the digest-frozen 0.5.0 tree
    (the both-directions half of the cap-removal arms)."""
    old = ROOT / "standards/plugin-ui-class-reference/0.5.0"
    documents = {
        name: json.loads((old / f"{name}.schema.json").read_bytes())
        for name in ("class-reference", "layout")
    }
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in documents.values()
    )
    return Draft202012Validator(documents["class-reference"], registry=registry)


def _ref_doc(version: str, **overrides: Any) -> dict[str, Any]:
    """A minimal reference stamped with the target schema's own const."""
    document = minimal_reference(**overrides)
    document["contract_version"] = version
    return document


def _page(i: int) -> dict[str, Any]:
    return {
        "id": f"page{i}",
        "title": f"Page {i}",
        "kind": "readings",
        "binding_slots": [],
    }


def _cannot(i: int) -> dict[str, Any]:
    return {
        "id": f"cannot-{i}",
        "aspect": "aspect",
        "reason": "reason",
        "author_action": "action",
    }


@pytest.mark.parametrize(
    ("name", "mutate", "size"),
    [
        pytest.param(
            "pages",
            lambda doc, n: doc.update(pages=[_page(i) for i in range(n)]),
            65,
            id="classref-pages",
        ),
        pytest.param(
            "layouts",
            lambda doc, n: doc.update(
                layouts=[
                    {
                        "page_id": f"capture{i}",
                        "sections": [
                            {
                                "id": "s",
                                "surface": "raised",
                                "children": [{"binding_id": "arm", "kind": "button"}],
                            }
                        ],
                    }
                    for i in range(n)
                ]
            ),
            17,
            id="classref-layouts",
        ),
        pytest.param(
            "cannot_derive",
            lambda doc, n: doc.update(cannot_derive=[_cannot(i) for i in range(n)]),
            65,
            id="classref-cannot-derive",
        ),
        pytest.param(
            "host_supplied",
            lambda doc, n: doc.update(
                slots={
                    "lanes": {"kind": "channels", "where_role": "digital_input"},
                    "cfg": {
                        "kind": "configuration",
                        "action": "otdp.logic_analyser.configure/1.0.0",
                        "host_supplied": [f"field{i}" for i in range(n)],
                    },
                }
            ),
            17,
            id="classref-host-supplied",
        ),
        pytest.param(
            "binding_slots",
            lambda doc, n: doc.update(
                pages=[
                    {
                        "id": "capture",
                        "title": "Capture",
                        "kind": "dataset",
                        "binding_slots": [f"slot{i}" for i in range(n)],
                    }
                ],
                slots={
                    "lanes": {"kind": "channels", "where_role": "digital_input"},
                },
            ),
            257,
            id="classref-binding-slots",
        ),
        pytest.param(
            "forbid",
            lambda doc, n: doc.update(
                expect={
                    "components": {},
                    "controls": {},
                    "forbid": [f"forbid-{i}" for i in range(n)],
                }
            ),
            65,
            id="classref-forbid",
        ),
        pytest.param(
            "must_not_be_wrapped_by",
            lambda doc, n: doc.update(
                expect={
                    "components": {
                        "digital-lanes": {
                            "count": "1",
                            "must_not_be_wrapped_by": [f"wrapper-{i}" for i in range(n)],
                        }
                    },
                    "controls": {},
                    "forbid": [],
                }
            ),
            65,
            id="classref-must-not-be-wrapped",
        ),
    ],
)
def test_classref_content_count_caps_are_gone(name: str, mutate: Any, size: int) -> None:
    """The declaration/inventory ceilings the widened ruling removes
    from class-reference.schema.json — 65 where the cap was 64, 257
    where it was 256, 17 where it was 16. Each site admits under the
    ACTIVE schema and is refused by the frozen 0.5.0 schema; the
    schema shape-checks content, it does not count it — a 65-member
    device must not be refused for arithmetic."""
    active = reference_validator()
    frozen = _frozen_reference_validator()
    document = _ref_doc(_version_of(active))
    mutate(document, size)
    assert active.is_valid(document), (
        f"the active class-reference schema still refuses {size} x "
        f"{name} — the content-count cap removal (issue #560) is not "
        "in the active tree"
    )
    frozen_document = _ref_doc(_version_of(frozen))
    mutate(frozen_document, size)
    assert not frozen.is_valid(frozen_document), (
        f"the frozen 0.5.0 schema admitted {size} x {name} its maxItems refuses"
    )


def test_composed_declaration_caps_are_gone() -> None:
    """The composed side of the same ruling: members 64, claims 64 and
    host_supplied 16 (composed-member-declaration) plus claims 64
    (composed-action-class) all refuse a 65-member device at the
    declaration schema the moment the layout fix lands — so they move
    in the same bump. Both directions, the two trees."""
    member_doc: dict[str, Any] = {
        "contract_version": "0.1.0",
        "members": [
            {
                "slot": f"slot{i}",
                "kind": "channels",
                "where_role": "digital_input",
                "page": "capture",
            }
            for i in range(65)
        ],
    }
    action_member_doc: dict[str, Any] = {
        "contract_version": "0.1.0",
        "members": [
            {
                "slot": "arm",
                "kind": "procedure",
                "claims": [f"com.lodestar.vx480.feature_{i}/1.0.0" for i in range(65)],
                "page": "capture",
            }
        ],
    }
    host_supplied_doc: dict[str, Any] = {
        "contract_version": "0.1.0",
        "members": [
            {
                "slot": "cfg",
                "kind": "configuration",
                "claims": ["com.lodestar.vx480.configure/1.0.0"],
                "host_supplied": [f"field{i}" for i in range(17)],
                "page": "capture",
            }
        ],
    }
    action_class_doc: dict[str, Any] = {
        "contract_version": "0.1.0",
        "urn": "otdp.action.lodestar_burst/1.0.0",
        "title": "Burst",
        "claims": [f"com.lodestar.vx480.burst_{i}/1.0.0" for i in range(65)],
        "input_schema": {"type": "object"},
        "side_effect": "state_change",
    }
    old = ROOT / "standards/plugin-ui-class-reference/0.5.0"
    for schema_name, document, size, site in (
        ("composed-member-declaration", member_doc, 65, "members"),
        ("composed-member-declaration", action_member_doc, 65, "member claims"),
        ("composed-member-declaration", host_supplied_doc, 17, "member host_supplied"),
        ("composed-action-class", action_class_doc, 65, "claims"),
    ):
        active_schema = json.loads((DIRECTORY / f"{schema_name}.schema.json").read_bytes())
        frozen_schema = json.loads((old / f"{schema_name}.schema.json").read_bytes())
        assert Draft202012Validator(active_schema).is_valid(document), (
            f"the active {schema_name} schema still refuses {size} x "
            f"{site} — the declaration ceiling removal (issue #560) is "
            "not in the active tree"
        )
        assert not Draft202012Validator(frozen_schema).is_valid(document), (
            f"the frozen 0.5.0 {schema_name} schema admitted {size} x {site} its maxItems refuses"
        )


def test_value_bounds_and_minima_stay() -> None:
    """What the ruling does NOT remove — the pin of the other half:
    every minItems stays (an empty pages/sections/children/members/
    claims array still refuses), the value bounds stay (span <=12,
    plot_index <=15, text bodies <=512), the composed-member profiles
    singleton stays (exactly one row: never zero, never two — the F1
    seam), and the plugin-ui-anchored lane/plot-series ceilings stay
    (data shape, not feature entries; record §2.4)."""
    active = _layout_validator_for(DIRECTORY / "layout.schema.json")
    version = _version_of(active)
    button = {"binding_id": "arm", "kind": "button"}
    # minItems survives at every removed-cap array.
    for empty in (
        {"contract_version": version, "pages": []},
        {"contract_version": version, "pages": [{"page_id": "p", "sections": []}]},
        {
            "contract_version": version,
            "pages": [
                {"page_id": "p", "sections": [{"id": "s", "surface": "raised", "children": []}]}
            ],
        },
    ):
        assert not active.is_valid(empty)
    # Value bounds survive: span 13 refuses (12 admits), text 513
    # refuses (512 admits), plot_index 16 refuses (15 admits).
    over_span = {
        "contract_version": version,
        "pages": [
            {
                "page_id": "p",
                "sections": [{"id": "s", "surface": "raised", "span": 13, "children": [button]}],
            }
        ],
    }
    assert not active.is_valid(over_span)
    ok_span = json.loads(json.dumps(over_span).replace("13", "12"))
    assert active.is_valid(ok_span)
    over_text = {
        "contract_version": version,
        "pages": [
            {
                "page_id": "p",
                "sections": [{"id": "s", "surface": "raised", "children": [{"body": "x" * 513}]}],
            }
        ],
    }
    assert not active.is_valid(over_text)
    ok_text = json.loads(json.dumps(over_text).replace("x" * 513, "x" * 512))
    assert active.is_valid(ok_text)
    over_plot = {
        "contract_version": version,
        "pages": [
            {
                "page_id": "p",
                "sections": [{"id": "s", "surface": "raised", "children": [{"plot_index": 16}]}],
            }
        ],
    }
    assert not active.is_valid(over_plot)
    ok_plot = json.loads(json.dumps(over_plot).replace("16", "15"))
    assert active.is_valid(ok_plot)
    # Nesting depth 3 by construction: a fourth level still refuses
    # (the depth cap is structural — $defs.node_leaf admits no section).
    deep = {"id": "inner", "surface": "raised", "children": [{"body": "x"}]}
    four_deep = {
        "contract_version": version,
        "pages": [
            {
                "page_id": "p",
                "sections": [
                    {
                        "id": "outer",
                        "surface": "raised",
                        "children": [
                            {
                                "id": "middle",
                                "surface": "raised",
                                "children": [
                                    {"id": "deep", "surface": "raised", "children": [deep]}
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    assert not active.is_valid(four_deep)
    # The composed-member profiles singleton: zero rows refuse, two
    # rows refuse, one admits (the F1 seam's closed bound, kept).
    member_schema = json.loads((DIRECTORY / "composed-member-declaration.schema.json").read_bytes())
    validator = Draft202012Validator(member_schema)
    profile = {
        "id": "com.lodestar.vx480/1.0.0",
        "title": "Lodestar VX-480 (fixture)",
        "channel_roles": ["digital_input"],
        "required_actions": ["com.lodestar.vx480.arm/1.0.0"],
        "optional_actions": [],
    }
    base = {
        "contract_version": "0.1.0",
        "members": [
            {"slot": "lanes", "kind": "channels", "where_role": "digital_input", "page": "capture"}
        ],
    }
    assert validator.is_valid({**base, "profiles": [profile]})
    assert not validator.is_valid({**base, "profiles": []})
    assert not validator.is_valid({**base, "profiles": [profile, profile]})
    # Every minItems on the declaration side survives too.
    assert not validator.is_valid({"contract_version": "0.1.0", "members": []})
    action_class = json.loads((DIRECTORY / "composed-action-class.schema.json").read_bytes())
    assert not Draft202012Validator(action_class).is_valid(
        {
            "contract_version": "0.1.0",
            "urn": "otdp.action.lodestar_burst/1.0.0",
            "title": "Burst",
            "claims": [],
            "input_schema": {"type": "object"},
            "side_effect": "state_change",
        }
    )


# --- the admission fold: adversary lanes 1 and 2 (RED-first batch) ---------------


def test_slot_variables_key_is_removed() -> None:
    """Lane 1 F1 probe 1 (D2 smuggling): the per-slot variable template was
    dropped at admission - nothing authored it and lane variables derive
    from the descriptor. A slot carrying a free-form variables object (the
    adversary's {default, unit, maximum} probe) must refuse."""
    document = minimal_reference(
        slots={
            "arm": {
                "kind": "procedure",
                "action": "otdp.logic_analyser.arm/1.0.0",
                "variables": {"default": 1.8, "unit": "V", "maximum": 5.0},
            }
        }
    )
    assert not reference_validator().is_valid(document)


def test_component_attribute_is_a_closed_selector_map() -> None:
    """Lane 1 F1 probe 2 (D2 smuggling): attribute maps count expressions
    onto the closed lane-kind selectors only - a data-bearing key such as
    the adversary's voltage_limit:{maximum:3.3} must refuse."""
    document = minimal_reference(
        expect={
            "components": {
                "digital-lanes": {
                    "count": "1",
                    "attribute": {"voltage_limit": {"maximum": 3.3}},
                }
            }
        }
    )
    assert not reference_validator().is_valid(document)


def test_attribute_selectors_are_the_lane_kinds() -> None:
    """The F1 closure keeps the designed vocabulary: the three lane-kind
    selectors with count-expression values still admit."""
    document = minimal_reference(
        expect={
            "components": {
                "digital-lanes": {
                    "count": "1",
                    "attribute": {"data-bw-lane-kind=channel": "{n_lanes}"},
                }
            }
        }
    )
    assert reference_validator().is_valid(document)


@pytest.mark.parametrize(
    "target",
    [">=0.3.1,garbage!!", ">=0.3.1 ", "=0.3.1"],
    ids=["trailing-garbage", "trailing-space", "bare-equals"],
)
def test_target_grammar_is_exact(target: str) -> None:
    """Lane 1 F8: the target grammar is anchored - the prefix-only pattern
    admitted arbitrary trailing bytes."""
    document = minimal_reference(targets={"plugin_ui": target})
    assert not reference_validator().is_valid(document), target


def test_seventeen_layout_pages_admit_both_ways_frozen_050_refused() -> None:
    """Lane 1 F7's alignment, carried across the 0.6.0 cap removal
    (issue #560): the block and the reference-side layouts stay ONE
    vocabulary with two writers — in 0.5.0 both refused seventeen pages
    at the seam cap (16); in 0.6.0 both admit it, the cap gone from
    each side by the same ruling. The writers agreeing is the invariant;
    the cap was 0.5.0's frozen spelling of it."""
    pages = [minimal_layout_page() for _ in range(17)]
    assert layout_validator().is_valid({"contract_version": "0.6.0", "pages": pages})
    assert reference_validator().is_valid(minimal_reference(layouts=pages))
    frozen_layout = _layout_validator_for(FROZEN_050_LAYOUT)
    frozen_reference = _frozen_reference_validator()
    assert not frozen_layout.is_valid({"contract_version": "0.5.0", "pages": pages})
    frozen_document = minimal_reference(layouts=pages)
    frozen_document["contract_version"] = "0.5.0"
    assert not frozen_reference.is_valid(frozen_document)


def test_sixteen_layout_pages_admit_both_ways() -> None:
    """The count that 0.5.0's seam cap admitted still admits — the
    removal widens, never narrows."""
    pages = [minimal_layout_page() for _ in range(16)]
    assert layout_validator().is_valid({"contract_version": "0.6.0", "pages": pages})
    assert reference_validator().is_valid(minimal_reference(layouts=pages))


def test_the_reference_declares_the_intermediation_forbid() -> None:
    """Lane 1 F2 (D7): the forbid arm extends past bw-confirm ancestors to
    any intermediating control on an energy-removing action; the class
    reference declares the check."""
    document = json.loads(REFERENCE.read_bytes())
    assert "intermediated-energy-removing-action" in document["expect"]["forbid"]


# --- the L5 widening and the retained-freeze arms (issue #463 L5) ---------------


@pytest.mark.parametrize(
    "kind",
    ["text", "select", "boolean"],
)
def test_control_kinds_widen_to_the_input_trio(kind: str) -> None:
    """L5: the layout vocabulary's control.kind enum widens to the six
    kinds; the trio admit as control nodes (RED against the 0.1.0 schema,
    which refuses them — the widening is what admits)."""
    layout: dict[str, Any] = {
        "contract_version": "0.6.0",
        "pages": [
            {
                "page_id": "capture",
                "sections": [
                    {
                        "id": "s",
                        "surface": "raised",
                        "children": [{"binding_id": "configure", "kind": kind}],
                    }
                ],
            }
        ],
    }
    assert layout_validator().is_valid(layout)


def test_control_kinds_still_admit_the_founding_kinds() -> None:
    """The widening is additive: the founding kinds keep admitting."""
    layout: dict[str, Any] = {
        "contract_version": "0.6.0",
        "pages": [
            {
                "page_id": "capture",
                "sections": [
                    {
                        "id": "s",
                        "surface": "raised",
                        "children": [
                            {"binding_id": "a", "kind": "button"},
                            {"binding_id": "b", "kind": "numeric"},
                            {"binding_id": "c", "kind": "rotary"},
                        ],
                    }
                ],
            }
        ],
    }
    assert layout_validator().is_valid(layout)


def test_retained_freeze_predecessor_dirs_still_exist() -> None:
    """Copy-never-move: the 0.1.0, 0.2.0, 0.4.0 and 0.5.0 family dirs and
    the 0.3.1 plugin-ui dir stay in the tree, digest-frozen by their
    corpus rows."""
    for relpath in (
        "standards/plugin-ui-class-reference/0.1.0",
        "standards/plugin-ui-class-reference/0.2.0",
        "standards/plugin-ui-class-reference/0.4.0",
        "standards/plugin-ui-class-reference/0.5.0",
        "standards/plugin-ui/0.3.1",
    ):
        assert (ROOT / relpath).is_dir(), f"predecessor dir removed: {relpath}"


def test_retained_freeze_predecessor_rows_verify_against_bytes() -> None:
    """The predecessor rows' digests still match the files' bytes — a
    retained version's rows are verified, never rewritten (CON-7)."""
    manifest = json.loads((ROOT / "standards/corpus-manifest.json").read_bytes())
    pins = {str(row["path"]): str(row["sha256"]) for row in manifest["files"]}
    checked = 0
    for directory, names in (
        (
            "plugin-ui-class-reference/0.1.0",
            ("class-reference.schema.json", "layout.schema.json", "class-logic_analyser.json"),
        ),
        (
            "plugin-ui-class-reference/0.2.0",
            ("class-reference.schema.json", "layout.schema.json", "class-logic_analyser.json"),
        ),
        (
            "plugin-ui-class-reference/0.4.0",
            ("class-reference.schema.json", "composed-action-class.schema.json"),
        ),
        (
            "plugin-ui-class-reference/0.5.0",
            (
                "class-reference.schema.json",
                "layout.schema.json",
                "composed-action-class.schema.json",
                "composed-member-declaration.schema.json",
                "class-logic_analyser.json",
                "class-dc_psu.json",
                "class-dmm.json",
                "class-oscilloscope.json",
                "class-function_generator.json",
                "class-electronic_load.json",
                "class-smu.json",
                "class-daq.json",
            ),
        ),
        (
            "plugin-ui/0.3.1",
            (
                "ui-manifest.schema.json",
                "binding-catalogue.schema.json",
                "configuration-preset.schema.json",
                "presentation-envelope.schema.json",
            ),
        ),
    ):
        for name in names:
            relpath = f"{directory}/{name}"
            assert relpath in pins, f"predecessor row missing: {relpath}"
            raw = (ROOT / "standards" / relpath).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == pins[relpath], (
                f"retained row diverges from its frozen bytes: {relpath}"
            )
            checked += 1
    assert checked == 24, f"expected 24 predecessor rows, checked {checked}"


def test_retained_freeze_predecessor_schemas_keep_their_own_consts() -> None:
    """The frozen schemas still pin their own versions — a retained
    version's const is frozen history, never re-stamped."""
    family = json.loads(
        (
            ROOT / "standards/plugin-ui-class-reference/0.1.0/class-reference.schema.json"
        ).read_bytes()
    )
    assert family["properties"]["contract_version"]["const"] == "0.1.0"
    layout = json.loads(
        (ROOT / "standards/plugin-ui-class-reference/0.1.0/layout.schema.json").read_bytes()
    )
    assert layout["properties"]["contract_version"]["const"] == "0.1.0"
    family_040 = json.loads(
        (
            ROOT / "standards/plugin-ui-class-reference/0.4.0/class-reference.schema.json"
        ).read_bytes()
    )
    assert family_040["properties"]["contract_version"]["const"] == "0.4.0"
    assert layout["$defs"]["control"]["properties"]["kind"]["enum"] == [
        "button",
        "numeric",
        "rotary",
    ]
    # The 0.5.0 predecessor (frozen at the 0.6.0 bump) keeps its own consts
    # AND its own children ceiling — the retired cap is frozen history too.
    family_050 = json.loads(
        (ROOT / "standards/plugin-ui-class-reference/0.5.0/layout.schema.json").read_bytes()
    )
    assert family_050["properties"]["contract_version"]["const"] == "0.5.0"
    for defs in ("section", "nested_section", "deep_section"):
        assert family_050["$defs"][defs]["properties"]["children"]["maxItems"] == 16
    manifest_schema = json.loads(
        (ROOT / "standards/plugin-ui/0.3.1/ui-manifest.schema.json").read_bytes()
    )
    assert manifest_schema["properties"]["contract_version"]["const"] == "0.3.1"


# --- copy fidelity against the frozen 0.5.0 predecessor (issue #560's bump) ------
#
# The verbatim-lift arms compare two 0.6.0 files with each other, so an
# edit applied identically to BOTH sides of a lift keeps every one of them
# green (the refute's equal-pair sabotage). This arm anchors each
# re-stamped 0.6.0 machine file to the digest-frozen 0.5.0 bytes instead.
# The 0.6.0 delta class is WIDER than a re-stamp: beside the version
# lines, the bump removes exactly sixteen ``maxItems`` count caps (five in
# layout — pages, sections and the three children depths; seven in
# class-reference — pages, layouts, cannot_derive, the slot branch's
# host_supplied, binding_slots, expect.forbid and
# must_not_be_wrapped_by; three in composed-member-declaration — members,
# claims, host_supplied; one in composed-action-class — claims) and
# states the honest bounds in layout's description. Both declared below,
# so anything beyond re-stamp plus the declared edits is caught.
# The previous predecessor's equality (0.5.0 == 0.4.0 modulo its re-stamp)
# is frozen history: both trees are digest-pinned by their corpus rows and
# verified by the retained-freeze arms, so it needs no live comparison.

PREDECESSOR = ROOT / "standards/plugin-ui-class-reference/0.5.0"
CLASS_FILES = (
    "class-daq.json",
    "class-dc_psu.json",
    "class-dmm.json",
    "class-electronic_load.json",
    "class-function_generator.json",
    "class-logic_analyser.json",
    "class-oscilloscope.json",
    "class-smu.json",
)

#: The declared cap-removal sites per schema, as JSON-pointer-ish paths
#: resolved against the parsed document (the ruled list, issue #560).
CAP_REMOVALS: dict[str, tuple[tuple[Any, ...], ...]] = {
    "layout.schema.json": (
        ("properties", "pages"),
        ("$defs", "layout_page", "properties", "sections"),
        ("$defs", "section", "properties", "children"),
        ("$defs", "nested_section", "properties", "children"),
        ("$defs", "deep_section", "properties", "children"),
    ),
    "class-reference.schema.json": (
        ("properties", "pages"),
        ("properties", "layouts"),
        ("properties", "cannot_derive"),
        ("$defs", "slot", "oneOf", 1, "properties", "host_supplied"),
        ("$defs", "page_template", "properties", "binding_slots"),
        ("$defs", "expect", "properties", "forbid"),
        ("$defs", "component_expect", "properties", "must_not_be_wrapped_by"),
    ),
    "composed-member-declaration.schema.json": (
        ("properties", "members"),
        ("$defs", "action_member", "properties", "claims"),
        ("$defs", "action_member", "properties", "host_supplied"),
    ),
    "composed-action-class.schema.json": (("properties", "claims"),),
}


def _resolve(document: dict[str, Any], path: tuple[Any, ...]) -> dict[str, Any]:
    node: Any = document
    for key in path:
        node = node[key]
    assert isinstance(node, dict)
    return node


def test_restamp_fidelity_every_060_machine_file_equals_050_modulo_the_declared_edits() -> None:
    """Copy fidelity against the frozen predecessor: every re-stamped
    machine file in 0.6.0 equals its 0.5.0 counterpart modulo the declared
    version-line re-stamp, the sixteen declared ``maxItems`` removals and
    layout's honest-bounds description, and NOTHING else — the eight class
    files change exactly their one ``contract_version`` line, and each
    family schema's parsed document equals its predecessor's parsed
    document after applying exactly those named edits. What this arm does
    NOT catch: an edit applied identically to BOTH version trees
    preserves the modulo equality and stays green here — that shape is
    caught by the retained-freeze digest arms over the 0.5.0 rows and by
    ``test_manifest_hashes_match_contract_files`` over every row; and a
    hand-forged predecessor corpus row defeats those too, which is the
    repin-only discipline (CON-7), outside what any in-tree comparison arm
    can catch."""
    import copy

    for name in CLASS_FILES:
        old = (PREDECESSOR / name).read_bytes()
        new = (DIRECTORY / name).read_bytes()
        stamp = b'"contract_version": "0.5.0"'
        assert old.count(stamp) == 1, name
        assert new == old.replace(stamp, b'"contract_version": "0.6.0"'), name
    for name, sites in CAP_REMOVALS.items():
        old = json.loads((PREDECESSOR / name).read_bytes())
        new = json.loads((DIRECTORY / name).read_bytes())
        expected = copy.deepcopy(old)
        expected["$id"] = old["$id"].replace("0.5.0", "0.6.0")
        if "title" in old:
            expected["title"] = old["title"].replace("0.5.0", "0.6.0")
        if name == "class-reference.schema.json":
            expected["properties"]["contract_version"]["const"] = "0.6.0"
            expected["properties"]["layouts"]["items"]["$ref"] = old["properties"]["layouts"][
                "items"
            ]["$ref"].replace("0.5.0", "0.6.0")
        if name == "layout.schema.json":
            expected["properties"]["contract_version"]["const"] = "0.6.0"
            expected["description"] = new["description"]
        for site in sites:
            del _resolve(expected, site)["maxItems"]
        assert expected == new, f"{name} drifted beyond the declared 0.6.0 edits"
    # The description delta is pinned by name: the false census claim is
    # gone, the count-free bound is stated.
    description = json.loads((DIRECTORY / "layout.schema.json").read_bytes())["description"]
    assert "gate-time census" not in description
    assert "pages <=16" not in description
    assert "shape-checks content, it does not count it" in description
    assert "renderer concern, not a validation one" in description


# --- the L11 widening and the dc_psu reference (issue #463 slot L11) ------------


class TestPlotKindWidening:
    """The 0.3.0 MINOR's substance: ``page_template.plot.kind`` widens
    const -> enum ``[digital_lanes, time_series]`` with per-kind
    conditionals — the lanes group machinery stays exactly as it was
    (digital_lanes), ``time_series`` carries the one structural field
    ``series: "numeric_variables"`` (the closed derivation rule), and
    ``waveform`` is deliberately NOT admitted (L13 widens again on its
    own evidence). RED against the 0.2.0 schema: time_series refuses,
    the widening is what admits. The L12 F4 settlement (2026-10-19
    record §5) makes ``series`` REQUIRED on ``time_series`` inside the
    same unreleased 0.3.0 window: a series-less time_series template is
    a document that does not exist in the corpus, and the tightening
    changes validity for exactly those."""

    def _page(self, plot: dict[str, Any]) -> dict[str, Any]:
        document = minimal_reference()
        document["pages"] = [
            {
                "id": "output",
                "title": "Output",
                "kind": "readings",
                "binding_slots": ["lanes"],
                "plot": plot,
            }
        ]
        return document

    def test_time_series_without_series_refuses(self) -> None:
        """The F4 settlement's RED arm (A9): a time_series plot template
        WITHOUT ``series`` fails schema validation after the tightening —
        absent-semantics would leave two spellings of one meaning and
        push a default into every consumer. The admit direction is
        ``test_time_series_with_the_series_rule_admits`` below (this arm
        replaces the pre-settlement ``test_time_series_plot_admits``,
        whose series-less admit assertion the settlement reverses)."""
        assert not reference_validator().is_valid(
            self._page({"kind": "time_series", "over_slot": "lanes"})
        )

    def test_time_series_with_the_series_rule_admits(self) -> None:
        assert reference_validator().is_valid(
            self._page(
                {
                    "kind": "time_series",
                    "over_slot": "lanes",
                    "series": "numeric_variables",
                }
            )
        )

    def test_time_series_with_group_machinery_refuses(self) -> None:
        assert not reference_validator().is_valid(
            self._page(
                {
                    "kind": "time_series",
                    "over_slot": "lanes",
                    "group_size": 8,
                }
            )
        )

    def test_digital_lanes_with_series_refuses(self) -> None:
        assert not reference_validator().is_valid(
            self._page(
                {
                    "kind": "digital_lanes",
                    "over_slot": "lanes",
                    "series": "numeric_variables",
                }
            )
        )

    def test_waveform_is_not_admitted(self) -> None:
        assert not reference_validator().is_valid(
            self._page({"kind": "waveform", "over_slot": "lanes"})
        )

    def test_series_value_is_closed(self) -> None:
        assert not reference_validator().is_valid(
            self._page(
                {
                    "kind": "time_series",
                    "over_slot": "lanes",
                    "series": "named_variables",
                }
            )
        )

    def test_both_committed_time_series_documents_carry_series(self) -> None:
        """A9's break-nothing half: the tightening changes validity for
        exactly the documents that do not exist — the only committed
        ``time_series`` documents (dc_psu L11, dmm L12) both carry
        ``series: "numeric_variables"`` and both still validate."""
        for path in (REFERENCE_PSU, REFERENCE_DMM):
            document = json.loads(path.read_bytes())
            plots = [page["plot"] for page in document["pages"] if "plot" in page]
            time_series = [p for p in plots if p["kind"] == "time_series"]
            assert time_series, path.name
            assert all(p.get("series") == "numeric_variables" for p in time_series), path.name
            assert reference_validator().is_valid(document), path.name


class TestDcPsuReference:
    """The committed ``class-dc_psu.json`` (L11): the first
    scalar/readings-shaped class — binding ``otdp.dc_psu/1.0.0``."""

    def test_the_committed_reference_validates(self) -> None:
        assert REFERENCE_PSU.is_file(), f"Missing {REFERENCE_PSU.name}"
        document = json.loads(REFERENCE_PSU.read_bytes())
        assert document["profile_id"] == "otdp.dc_psu/1.0.0"
        assert reference_validator().is_valid(document)

    def test_the_reference_binds_the_catalogued_class_actions(self) -> None:
        """Every action the reference names exists in the OTDP catalogue's
        dc_psu row, and every required action (configure, output, measure)
        is bound."""
        document = json.loads(REFERENCE_PSU.read_bytes())
        catalog = json.loads(OTDP_CATALOG.read_bytes())
        profile = next(p for p in catalog["profiles"] if p["id"] == document["profile_id"])
        bound = {slot["action"] for slot in document["slots"].values() if "action" in slot}
        assert bound <= set(catalog["actions"])
        assert set(profile["required_actions"]) <= bound

    def test_dc_psu_numbers_are_structural_only(self) -> None:
        """D2: the PSU reference's only numbers are the layout spans
        (12, 7, 5) and the trend section's plot_index (0); its only
        pure-numeric string is the count-arity literal "1"."""
        document = json.loads(REFERENCE_PSU.read_bytes())
        numbers: list[int | float] = []
        numeric_strings: list[str] = []

        def walk(node: Any) -> None:
            if isinstance(node, bool):
                return
            if isinstance(node, (int, float)):
                numbers.append(node)
            elif isinstance(node, str):
                try:
                    float(node)
                except ValueError:
                    return
                numeric_strings.append(node)
            elif isinstance(node, dict):
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(document)
        assert set(numbers) == {0, 12, 7, 5}
        assert set(numeric_strings) == {"1"}

    def test_dc_psu_layouts_carry_no_text_nodes(self) -> None:
        document = json.loads(REFERENCE_PSU.read_bytes())

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                if "body" in node:
                    pytest.fail("reference layout carries a text node")
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        for layout_page in document.get("layouts", []):
            walk(layout_page)

    def test_dc_psu_controls_match_the_class_ladder(self) -> None:
        """configure is preset-mediated at birth, the output toggle
        declares a deviation (the directional §C.1 presentation is beyond
        the per-action vocabulary — the record's §2.2); measure needs no
        control (the dataset slot is page-covered)."""
        document = json.loads(REFERENCE_PSU.read_bytes())
        controls = document["expect"]["controls"]
        assert controls == {
            "otdp.dc_psu.configure/1.0.0": "preset",
            "otdp.dc_psu.output/1.0.0": "deviation",
        }

    def test_dc_psu_declares_the_analyser_forbid_set(self) -> None:
        """The analyser's four forbid ids stand (the record's §2): the
        intermediated-energy-removing-action id declares the class's
        intent even though the gate's D7 slug set does not yet name
        output."""
        document = json.loads(REFERENCE_PSU.read_bytes())
        assert set(document["expect"]["forbid"]) == {
            "confirm-wrapped-run-action",
            "color-role-hint-on-lane",
            "untraceable-lane-label",
            "intermediated-energy-removing-action",
        }

    def test_dc_psu_cannot_derive_names_the_mockup_elements(self) -> None:
        """Every cannot_derive id traces to a mockup element (the record's
        §2.3 table): the six ids, verbatim."""
        document = json.loads(REFERENCE_PSU.read_bytes())
        ids = {str(row["id"]) for row in document["cannot_derive"]}
        assert ids == {
            "output-control",
            "setpoint-staging",
            "margin-alert",
            "limit-overlay",
            "presets",
            "channel-names",
        }


class TestDmmReference:
    """The committed ``class-dmm.json`` (L12): the observation-pure class
    — binding ``otdp.dmm/1.0.0``, no sourcing action, no directional
    safety surface, no capture view."""

    def test_the_committed_reference_validates(self) -> None:
        assert REFERENCE_DMM.is_file(), f"Missing {REFERENCE_DMM.name}"
        document = json.loads(REFERENCE_DMM.read_bytes())
        assert document["profile_id"] == "otdp.dmm/1.0.0"
        assert reference_validator().is_valid(document)

    def test_the_reference_binds_the_catalogued_class_actions(self) -> None:
        """Every action the reference names exists in the OTDP catalogue's
        dmm row, and every required action (configure, measure) is
        bound."""
        document = json.loads(REFERENCE_DMM.read_bytes())
        catalog = json.loads(OTDP_CATALOG.read_bytes())
        profile = next(p for p in catalog["profiles"] if p["id"] == document["profile_id"])
        bound = {slot["action"] for slot in document["slots"].values() if "action" in slot}
        assert bound <= set(catalog["actions"])
        assert set(profile["required_actions"]) <= bound

    def test_dmm_numbers_are_structural_only(self) -> None:
        """D2: the dmm reference's only numbers are the layout spans
        (12, 7, 5) and the trend section's plot_index (0); its only
        pure-numeric string is the count-arity literal "1"."""
        document = json.loads(REFERENCE_DMM.read_bytes())
        numbers: list[int | float] = []
        numeric_strings: list[str] = []

        def walk(node: Any) -> None:
            if isinstance(node, bool):
                return
            if isinstance(node, (int, float)):
                numbers.append(node)
            elif isinstance(node, str):
                try:
                    float(node)
                except ValueError:
                    return
                numeric_strings.append(node)
            elif isinstance(node, dict):
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(document)
        assert set(numbers) == {0, 12, 7, 5}
        assert set(numeric_strings) == {"1"}

    def test_dmm_layouts_carry_no_text_nodes(self) -> None:
        document = json.loads(REFERENCE_DMM.read_bytes())

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                if "body" in node:
                    pytest.fail("reference layout carries a text node")
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        for layout_page in document.get("layouts", []):
            walk(layout_page)

    def test_dmm_controls_match_the_class_ladder(self) -> None:
        """configure is preset-mediated at birth (the function/range/
        aperture/autozero surface is inexpressible at L2 — the record's
        §3); measure needs no control (the dataset slot is page-covered
        via the plot figure)."""
        document = json.loads(REFERENCE_DMM.read_bytes())
        controls = document["expect"]["controls"]
        assert controls == {
            "otdp.dmm.configure/1.0.0": "preset",
        }

    def test_dmm_declares_the_observation_pure_forbid_set(self) -> None:
        """Three forbid ids: the family-generic carry WITHOUT the
        energy-removing id — dmm has no energy-removing action and cannot
        acquire one within its profile, so dc_psu's intent declaration
        would be vacuous about a surface that cannot exist (the record's
        §3, the drop with its reason recorded)."""
        document = json.loads(REFERENCE_DMM.read_bytes())
        assert set(document["expect"]["forbid"]) == {
            "confirm-wrapped-run-action",
            "color-role-hint-on-lane",
            "untraceable-lane-label",
        }

    def test_dmm_cannot_derive_names_the_mockup_elements(self) -> None:
        """Every cannot_derive id traces to a mockup element (the record's
        §3 table): the five ids, verbatim."""
        document = json.loads(REFERENCE_DMM.read_bytes())
        ids = {str(row["id"]) for row in document["cannot_derive"]}
        assert ids == {
            "function-selection",
            "range-margin-alert",
            "range-overlay",
            "presets",
            "channel-names",
        }


# --- the 0.5.0 composed-member declaration (gateway #556 track B) ---------------
#
# The layer-2 declaration document of the composed-member mechanism
# (`.claude/deep-review/2026-10-25-issue556-track-b-vocabularies.md` §3). Every
# closed set below is lifted from an owner that already ships it: the slot
# vocabulary from ``class-reference.schema.json`` ``$defs.slot`` and its
# ``page_template`` block, the claim pattern from
# ``composed-action-class.schema.json`` ``$defs.claimed_action_urn``, and the
# vendor profile row from
# ``standards/otdp/0.2.4/device-profile-catalog.schema.json``
# ``properties.profiles.items``. The arms below prove the lifts held: each
# refusal here names a value the owner's own vocabulary does not admit.

MEMBER_DECLARATION = (
    ROOT / "standards/plugin-ui-class-reference/0.6.0" / "composed-member-declaration.schema.json"
)


def member_declaration_validator() -> Draft202012Validator:
    assert MEMBER_DECLARATION.is_file(), (
        f"Missing {MEMBER_DECLARATION.name}: the composed-member "
        "declaration schema (arrived 0.5.0; issue #556 track B, slice B2)"
    )
    schema = json.loads(MEMBER_DECLARATION.read_bytes())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def minimal_member_declaration(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "contract_version": "0.1.0",
        "members": [
            {
                "slot": "lanes",
                "kind": "channels",
                "where_role": "digital_input",
                "page": "capture",
            },
            {
                "slot": "arm",
                "kind": "procedure",
                "claims": ["com.meridian.m400.arm/1.0.0"],
                "page": "capture",
            },
        ],
    }
    document.update(overrides)
    return document


def test_member_declaration_minimal_document_validates() -> None:
    assert member_declaration_validator().is_valid(minimal_member_declaration())


def test_member_declaration_carries_its_own_dialect_version() -> None:
    """The dialect is decoupled from the family directory version (the
    composed-action-class precedent): a pinned document stays valid across
    family bumps, so the family version is never a valid dialect value."""
    validator = member_declaration_validator()
    assert validator.is_valid(minimal_member_declaration(contract_version="0.1.0"))
    assert not validator.is_valid(minimal_member_declaration(contract_version="0.6.0"))
    document = minimal_member_declaration()
    del document["contract_version"]
    assert not validator.is_valid(document)


def test_member_declaration_kind_set_is_closed() -> None:
    """The four kinds are the reference's own slot vocabulary: the channels
    branch's const plus the action branch's enum, verbatim. The reference's
    fourth branch (vendor_actions) is a coverage hook with no member surface,
    so it is not a member kind."""
    validator = member_declaration_validator()
    for kind, extra in (
        ("channels", {"where_role": "digital_input"}),
        ("dataset", {"claims": ["com.meridian.m400.capture/1.0.0"]}),
        ("configuration", {"claims": ["com.meridian.m400.configure/1.0.0"]}),
        ("procedure", {"claims": ["com.meridian.m400.arm/1.0.0"]}),
    ):
        document = minimal_member_declaration(
            members=[{"slot": "s", "kind": kind, "page": "capture", **extra}]
        )
        assert validator.is_valid(document), kind
    document = minimal_member_declaration(
        members=[{"slot": "s", "kind": "envelope", "page": "capture"}]
    )
    assert not validator.is_valid(document)


@pytest.mark.parametrize("field", ["slot", "kind", "page"])
def test_member_declaration_rejects_missing_member_field(field: str) -> None:
    document = minimal_member_declaration()
    del document["members"][0][field]
    assert not member_declaration_validator().is_valid(document)


def test_member_declaration_requires_claims_on_action_members() -> None:
    """An action member with no claim names no action, so it composes
    nothing: the minimum is one claim, exactly as the composed action class
    requires one."""
    document = minimal_member_declaration()
    del document["members"][1]["claims"]
    assert not member_declaration_validator().is_valid(document)
    document = minimal_member_declaration()
    document["members"][1]["claims"] = []
    assert not member_declaration_validator().is_valid(document)


def test_member_declaration_refuses_the_reference_singular_action_field() -> None:
    """A member claims URNs; it does not inherit the reference slot's
    singular ``action`` field. A document carrying ``action`` is refused
    rather than silently carrying a field no consumer reads."""
    document = minimal_member_declaration()
    document["members"][1]["action"] = "otdp.logic_analyser.arm/1.0.0"
    assert not member_declaration_validator().is_valid(document)


def test_member_declaration_channels_member_refuses_action_fields() -> None:
    """The channels branch carries the reference's channels fields only;
    a claim on it would name an action the lane derivation never reads."""
    document = minimal_member_declaration()
    document["members"][0]["claims"] = ["com.meridian.m400.arm/1.0.0"]
    assert not member_declaration_validator().is_valid(document)


def test_member_declaration_plot_belongs_to_dataset_members() -> None:
    """V5: the plot field is the dataset member's — a vendor chooses among
    the existing three kinds for a page that hosts no plot template. The
    plot spec is the family schema's own ``page_template.plot`` block, so
    its per-kind conditionals apply unchanged."""
    validator = member_declaration_validator()
    dataset = {
        "slot": "capture",
        "kind": "dataset",
        "claims": ["com.meridian.m400.capture/1.0.0"],
        "page": "capture",
    }
    plot = {"kind": "time_series", "over_slot": "capture", "series": "numeric_variables"}
    assert validator.is_valid(minimal_member_declaration(members=[{**dataset, "plot": plot}]))
    # The plot vocabulary is the existing three kinds: a fourth kind is a
    # dual-family standards motion, never a member field.
    assert not validator.is_valid(
        minimal_member_declaration(members=[{**dataset, "plot": {**plot, "kind": "spectrum"}}])
    )
    # time_series requires the closed series rule (the 0.3.0 conditional).
    assert not validator.is_valid(
        minimal_member_declaration(
            members=[{**dataset, "plot": {"kind": "time_series", "over_slot": "capture"}}]
        )
    )
    # digital_lanes may not carry the series rule.
    assert not validator.is_valid(
        minimal_member_declaration(
            members=[
                {
                    **dataset,
                    "plot": {
                        "kind": "digital_lanes",
                        "over_slot": "capture",
                        "series": "numeric_variables",
                    },
                }
            ]
        )
    )
    # A non-dataset member hosts no plot of its own.
    procedure = {
        "slot": "arm",
        "kind": "procedure",
        "claims": ["com.meridian.m400.arm/1.0.0"],
        "page": "capture",
    }
    assert not validator.is_valid(minimal_member_declaration(members=[{**procedure, "plot": plot}]))


def vendor_profile_row() -> dict[str, Any]:
    return {
        "id": "com.meridian.m400/1.0.0",
        "title": "Meridian M-400",
        "channel_roles": ["digital_input"],
        "required_actions": ["com.meridian.m400.arm/1.0.0"],
        "optional_actions": [],
    }


def test_member_declaration_profile_row_is_the_catalog_shape_verbatim() -> None:
    """The optional vendor profile row is the device-profile-catalog's own
    row shape: five required keys, no others. Its ``id`` carries no pattern
    in the owner either, which is what lets a vendor profile id (outside the
    corpus ``otdp.*`` namespace) validate here."""
    validator = member_declaration_validator()
    profile = vendor_profile_row()
    assert validator.is_valid(minimal_member_declaration(profiles=[profile]))
    for field in ("id", "title", "channel_roles", "required_actions", "optional_actions"):
        incomplete = {key: value for key, value in profile.items() if key != field}
        assert not validator.is_valid(minimal_member_declaration(profiles=[incomplete])), field
    assert not validator.is_valid(minimal_member_declaration(profiles=[{**profile, "extra": True}]))


def test_member_declaration_profiles_is_an_array_of_exactly_one_row() -> None:
    """The F1 seam: the vendor profile row rides the PLURAL ``profiles``
    key — an array of exactly one row — because that is the key the
    canonical validator's profile map reads (``documents[*].profiles`` in
    ``_target_findings``), the same spelling the device-profile-catalog
    itself uses. Under the first draft's singular ``profile`` object the
    schema admitted a key no reader owns and the reader read a key the
    schema refuses (``additionalProperties: false``): nothing could be both
    schema-valid and validator-readable. The bounds are part of the
    contract — one row per document, never zero, never two."""
    validator = member_declaration_validator()
    profile = vendor_profile_row()
    assert validator.is_valid(minimal_member_declaration(profiles=[profile]))
    # Zero rows state no profile: refuse rather than carry an empty array.
    assert not validator.is_valid(minimal_member_declaration(profiles=[]))
    # Two rows would mint two vendor profiles from one declaration; the
    # document states one (a second profile is a second document).
    assert not validator.is_valid(
        minimal_member_declaration(profiles=[profile, vendor_profile_row()])
    )
    # The singular spelling is refused, not tolerated: a document carrying
    # it must fail the schema, never pass while contributing nothing to the
    # validator's profile map.
    assert not validator.is_valid(minimal_member_declaration(profile=profile))


def _member_schema() -> dict[str, Any]:
    schema: dict[str, Any] = json.loads(MEMBER_DECLARATION.read_bytes())
    return schema


def test_member_declaration_plot_is_the_reference_plot_block_verbatim() -> None:
    """V5's plot vocabulary is the reference's own, not a second one: the
    member's plot def is structurally identical to
    ``page_template.plot``, per-kind conditionals included. A widening here
    without a widening there would fork the vocabulary."""
    reference_plot = schemas()["class-reference"]["$defs"]["page_template"]["properties"]["plot"]
    assert _member_schema()["$defs"]["plot"] == reference_plot


def test_member_declaration_channels_fields_are_the_reference_branch() -> None:
    """The channels member carries the reference's channels-branch fields
    and their closed sets unchanged (``key`` and ``label`` are consts)."""
    reference_branch = schemas()["class-reference"]["$defs"]["slot"]["oneOf"][0]
    properties = _member_schema()["$defs"]["channels_member"]["properties"]
    for name in ("kind", "where_role", "key", "label"):
        assert properties[name] == reference_branch["properties"][name], name


def test_member_declaration_action_fields_are_the_reference_branch() -> None:
    """The action member carries the reference's action-branch fields and
    their closed sets unchanged; only the singular ``action`` is replaced by
    a claim set (the next arm)."""
    reference_branch = schemas()["class-reference"]["$defs"]["slot"]["oneOf"][1]
    properties = _member_schema()["$defs"]["action_member"]["properties"]
    for name in ("kind", "when_declared", "schema_source", "host_supplied"):
        assert properties[name] == reference_branch["properties"][name], name


def test_member_declaration_claims_replace_the_reference_singular_action() -> None:
    """A member claims URNs; the claim pattern is the composed action
    class's own, so both pinned document kinds admit exactly the same naming
    seam. The reference's singular ``action`` does not survive into a member."""
    reference_branch = schemas()["class-reference"]["$defs"]["slot"]["oneOf"][1]
    assert "action" in reference_branch["properties"]
    member = _member_schema()
    assert "action" not in member["$defs"]["action_member"]["properties"]
    composed = json.loads((DIRECTORY / "composed-action-class.schema.json").read_bytes())
    assert member["$defs"]["claimed_action_urn"] == composed["$defs"]["claimed_action_urn"]


def test_member_declaration_profile_row_is_the_catalog_profile_row() -> None:
    """The optional vendor profile row is the device-profile-catalog's row
    shape verbatim — the shape the canonical validator's profile map already
    reads, so a vendor row resolves under the existing rule."""
    catalog_schema = json.loads(
        (ROOT / "standards/otdp/0.2.4/device-profile-catalog.schema.json").read_bytes()
    )
    assert (
        _member_schema()["$defs"]["vendor_profile"]
        == catalog_schema["properties"]["profiles"]["items"]
    )


def test_member_declaration_page_id_is_the_reference_page_id_shape() -> None:
    """A member names an existing reference page by the reference's own page
    id shape; the existence check is a document-pair rule the derivation
    owns."""
    reference_page_id = schemas()["class-reference"]["$defs"]["page_template"]["properties"]["id"]
    assert _member_schema()["$defs"]["page_id"] == reference_page_id


def test_member_declaration_refuses_unknown_top_level_keys() -> None:
    """The document states members (and at most one profile row); a catalog
    or action-class key set on the same pin is the ambiguity the derivation
    refuses, and the schema refuses it too rather than carrying a field no
    reader owns."""
    validator = member_declaration_validator()
    extras: tuple[dict[str, Any], ...] = (
        {"actions": {}},
        {"urn": "otdp.action.m400/1.0.0"},
        {"claims": []},
    )
    for extra in extras:
        assert not validator.is_valid(minimal_member_declaration(**extra)), extra
