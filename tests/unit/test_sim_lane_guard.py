# tests/unit/test_sim_lane_guard.py
"""Slice 6 (issue #228) CR-44: sim-lane structural separation.

The sim-fixture lane (``interfaces/app.py`` ``_load_sim_plugin``) is bare
importlib with no verification. It must accept ONLY the fixed in-tree
fixture map (``_SIM_PLUGINS``): registry packages, and anything else that
happens to sit under the simulator plugins root, are structurally excluded.

Acceptance F2: pointing ``_load_sim_plugin`` at a package-sourced module
fails the guard; a registered sim fixture loads.

author: Stephen Eaton
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from benchweave.interfaces import app as app_module
from benchweave.vendoring import sim_plugins_root

#: The registered module names — derived from the map, never hand-copied,
#: so a map edit moves this test with it.
REGISTERED = tuple(module for _, module in app_module._SIM_PLUGINS)


@pytest.mark.parametrize("name", REGISTERED)
def test_registered_sim_fixture_loads(name: str) -> None:
    """F2's control arm: every registered in-tree fixture still loads."""
    module = app_module._load_sim_plugin(name)
    assert module.__name__ == name.replace("-", "_")
    assert callable(module.create_plugin)


def _refusal(name: str) -> BaseException | None:
    """Call the lane and return its refusal, or ``None`` when it LOADED.

    Written as try/except rather than ``pytest.raises`` on purpose: with the
    guard reverted this fails on "loaded the unregistered module" (the real
    defect), never on a missing exception attribute.
    """
    try:
        app_module._load_sim_plugin(name)
    except ValueError as exc:
        return exc
    return None


def test_sim_lane_refuses_in_tree_plugin_outside_the_map(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real module under the sim root that the map does not register.

    ``sim_scope`` is an in-tree test plugin with a loadable ``plugin.py``
    under ``plugins/benchweave`` — exactly the class the bare importlib used
    to load. It is not a registered sim fixture, so the lane refuses it
    before the import machinery runs.

    "Never imported" is proved with an import spy, not with
    ``"sim_scope" not in sys.modules``: another suite legitimately loads
    ``sim_scope`` under that same name, so in a full run the module IS in
    ``sys.modules`` before this test — the first version of this assertion
    failed only in the full suite.
    """
    sim_scope = sim_plugins_root() / "sim_scope" / "src" / "benchweave_sim_scope"
    assert (sim_scope / "plugin.py").is_file()  # the plant is really loadable
    imports: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        importlib.util, "spec_from_file_location", lambda *args: imports.append(args)
    )

    refused = _refusal("sim_scope")
    assert refused is not None, "the sim lane loaded an unregistered in-tree module"
    assert getattr(refused, "reason", None) == "sim_fixture_unregistered"
    assert imports == []  # the import machinery was never reached


def test_sim_lane_refuses_package_sourced_plant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F2's kill direction: a package-sourced module planted under the sim root.

    The plant is a registry package's extracted implementation module — the
    bytes a cache holds — placed where the lane builds its path from a name.
    The name is not registered, so nothing imports (the KILL is the plant
    loading; the ``sys.modules`` and marker assertions make that falsifiable).
    """
    planted_root = tmp_path / "sim-root"
    planted = planted_root / "planted_pkg" / "src" / "benchweave_planted_pkg"
    planted.mkdir(parents=True)
    (planted / "plugin.py").write_bytes(
        b"import sys\n"
        b"sys._sim_lane_plant_loaded = True\n"
        b"def create_plugin(now_fn, monotonic_ns_fn):\n"
        b"    return object()\n"
    )
    monkeypatch.setattr(app_module, "sim_plugins_root", lambda: planted_root)
    monkeypatch.delitem(sys.modules, "planted_pkg", raising=False)
    monkeypatch.delattr(sys, "_sim_lane_plant_loaded", raising=False)

    refused = _refusal("planted_pkg")
    assert refused is not None, "the sim lane loaded a package-sourced plant"
    assert getattr(refused, "reason", None) == "sim_fixture_unregistered"
    assert "planted_pkg" not in sys.modules  # the import machinery never ran
    assert not hasattr(sys, "_sim_lane_plant_loaded")  # the plant's body never executed


@pytest.mark.parametrize(
    "name",
    [
        "",
        "SIM_PSU",
        "sim_psu ",
        "../sim_psu",
        "sim_psu/../sim_controller",
        "sim_psu/src/benchweave_sim_psu/plugin.py",
        "benchweave.sim_psu",
        "/plugins/benchweave/sim_psu",
        "..",
    ],
)
def test_sim_lane_refuses_non_registered_shapes(name: str) -> None:
    """Only the exact registered names resolve — no shape, case or path variant."""
    refused = _refusal(name)
    assert refused is not None, f"the sim lane loaded unregistered name {name!r}"
    assert getattr(refused, "reason", None) == "sim_fixture_unregistered"


def test_sim_lane_map_is_the_in_tree_fixture_set() -> None:
    """The structural guard: the map names in-tree fixtures and nothing else.

    Every registered module resolves to a file UNDER the simulator plugins
    root (never a cache, never a path elsewhere), and the set of registered
    names is exactly the map — the lane has no other way to reach a module.
    """
    root = sim_plugins_root().resolve()
    assert set(REGISTERED) == {"sim_psu", "sim_controller"}
    for name in REGISTERED:
        plugin_file = (root / name / "src" / f"benchweave_{name}" / "plugin.py").resolve()
        assert plugin_file.is_relative_to(root)
        assert plugin_file.is_file()
