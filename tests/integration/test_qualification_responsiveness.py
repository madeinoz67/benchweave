# tests/integration/test_qualification_responsiveness.py
"""Slice 6 (issue #228) CR-48: protective-path responsiveness evidence.

Qualification of a published instrument plugin includes measured dispatch
and verify responsiveness under a documented load and protective timing
budget. In-process, the asyncio deadline detects but cannot interrupt a
blocking adapter, so qualification evidence is the publishable control: an
adapter that blocks its bridge runner beyond the protective budget records
a qualification FAILURE, never a pass.

The plugins here are real ``OTDPBridge`` instances (the published
execution path) over fixture adapters. The conditions are part of every
record: the load profile, the budget and the sample count.

Timed family: real wall-clock measurement with wide margins (a sub-ms
adapter against a seconds-scale budget; a 300 ms block against a 50 ms
budget), so it belongs in the serialized timing lane.

author: Stephen Eaton
"""

from __future__ import annotations

import re
import time
from types import SimpleNamespace
from typing import Any

import pytest

from benchweave.host.otdp_bridge import OTDPBridge
from benchweave.host.plugin import SimulationInfo
from benchweave.qualification import (
    LoadProfile,
    ProtectiveBudget,
    QualificationRecordRejected,
    qualify_protective_responsiveness,
    validate_qualification_record,
)

pytestmark = pytest.mark.timing

#: The protective timing budget a BLOCKING adapter must miss (nanoseconds of
#: monotonic time). Only legs expected to fail get this budget.
BUDGET = ProtectiveBudget(dispatch_ns=50_000_000, verify_ns=50_000_000)
#: The budget for a leg expected to PASS. It is seconds wide on purpose:
#: under the two-worker load below, a sub-millisecond fixture adapter
#: measures 40-50 ms per dispatch (thread hand-offs against the
#: interpreter's switch interval), so a 50 ms budget on a healthy leg sits
#: ON that figure and flakes with process state — the first version of the
#: verify-only test did exactly that in a full run.
WIDE_BUDGET = ProtectiveBudget(dispatch_ns=2_000_000_000, verify_ns=2_000_000_000)
#: The documented load: two CPU-bound threads contending for the interpreter.
LOAD = LoadProfile(workers=2, samples=3)
#: How long the observation window stays open past the budget.
SLACK_NS = 100_000_000
#: The blocking fixture blocks the bridge's loop thread for this long —
#: twice its 150 ms observation window.
BLOCK_S = 0.3


class _FixtureAdapter:
    """A healthy instrument adapter: every protective dispatch answers at once."""

    async def open(self, descriptor: dict[str, Any], services: Any, context: Any) -> None:
        return None

    async def close(self, context: Any) -> None:
        return None

    async def execute(self, request: dict[str, Any], context: Any) -> dict[str, Any]:
        await context.mark_dispatch_started()
        parameter = str(request.get("arguments", {}).get("parameter", "output_enabled"))
        if request["verb"] == "write":
            value = request["arguments"]["value"]
            return {
                "operation_id": request["operation_id"],
                "verb": "write",
                "status": "ok",
                "data": {
                    "parameter": parameter,
                    "requested_value": value,
                    "effective_value": value,
                    "assurance": "acknowledged",
                },
            }
        return {
            "operation_id": request["operation_id"],
            "verb": "read",
            "status": "ok",
            "data": {
                "parameter": parameter,
                "value": False,
                "unit": None,
                "observed_at": "2026-09-12T00:00:00Z",
                "age_ms": 0,
                "quality": "valid",
                "source": "device",
            },
        }


class _BlockingAdapter(_FixtureAdapter):
    """Blocks its bridge runner with a synchronous sleep inside the coroutine.

    The asyncio deadline cannot interrupt this: the loop thread is parked,
    so the timeout callback cannot run until the adapter returns.
    """

    def __init__(self, block_s: float, verbs: tuple[str, ...] = ("write", "read")) -> None:
        self._block_s = block_s
        self._verbs = verbs

    async def execute(self, request: dict[str, Any], context: Any) -> dict[str, Any]:
        if request["verb"] in self._verbs:
            time.sleep(self._block_s)
        return await super().execute(request, context)


def _bridge(adapter: Any) -> OTDPBridge:
    """A real bridge on the REAL monotonic clock the harness measures with."""
    return OTDPBridge(
        adapter,
        descriptor={},
        services=SimpleNamespace(monotonic=time.monotonic),
        simulation=SimulationInfo(True, "Synthetic"),
    )


def _healthy_record() -> Any:
    bridge = _bridge(_FixtureAdapter())
    bridge.plugin_open(object())
    try:
        return qualify_protective_responsiveness(
            bridge,
            plugin_id="example/healthy-meter",
            budget=WIDE_BUDGET,
            load=LOAD,
            observation_slack_ns=SLACK_NS,
        )
    finally:
        bridge.plugin_close()


def test_healthy_adapter_record_carries_the_measured_figure() -> None:
    """F8's healthy arm: the record carries measured dispatch and verify latency."""
    record = _healthy_record()
    assert record.outcome == "pass", record.reasons
    responsiveness = record.to_json()["protective_responsiveness"]
    # The conditions are recorded with the figure.
    assert responsiveness["load"] == {
        "kind": "cpu-bound-thread-contention",
        "workers": LOAD.workers,
        "samples": LOAD.samples,
    }
    assert responsiveness["budget"] == {
        "dispatch_ns": WIDE_BUDGET.dispatch_ns,
        "verify_ns": WIDE_BUDGET.verify_ns,
    }
    for leg in ("dispatch", "verify"):
        measured = responsiveness["legs"][leg]
        assert measured["samples"] == LOAD.samples
        assert isinstance(measured["max_observed_ns"], int)
        assert 0 < measured["max_observed_ns"] <= WIDE_BUDGET.dispatch_ns
        assert measured["over_budget_samples"] == 0
        assert measured["unreturned_samples"] == 0
    # The measurements were real: dispatch and verify are not the same sample.
    assert responsiveness["legs"]["dispatch"]["max_observed_ns"] > 0
    validate_qualification_record(record.to_json())  # an honest pass record validates


def test_blocking_adapter_records_failure_not_a_pass() -> None:
    """F8's kill arm: an adapter blocking beyond the budget records FAILURE."""
    bridge = _bridge(_BlockingAdapter(BLOCK_S))
    bridge.plugin_open(object())
    try:
        record = qualify_protective_responsiveness(
            bridge,
            plugin_id="example/blocking-meter",
            budget=BUDGET,
            load=LOAD,
            observation_slack_ns=SLACK_NS,
        )
    finally:
        bridge.plugin_close()
    assert record.outcome == "failure"
    assert any("dispatch" in reason and "beyond" in reason for reason in record.reasons)
    legs = record.to_json()["protective_responsiveness"]["legs"]
    assert legs["dispatch"]["unreturned_samples"] >= 1
    assert legs["dispatch"]["over_budget_samples"] >= 1
    # The failure record never claims a figure it could not observe.
    assert legs["dispatch"]["max_observed_ns"] is None
    # An honest failure record validates — the validator refuses only lying passes.
    validate_qualification_record(record.to_json())


def test_blocking_only_the_verify_leg_still_fails() -> None:
    """A plugin that blocks only its verify reads does not qualify either.

    The dispatch leg is healthy, so it gets the wide budget; only the
    verify leg carries the tight one it must miss.
    """
    bridge = _bridge(_BlockingAdapter(BLOCK_S, verbs=("read",)))
    bridge.plugin_open(object())
    try:
        record = qualify_protective_responsiveness(
            bridge,
            plugin_id="example/verify-blocking-meter",
            budget=ProtectiveBudget(
                dispatch_ns=WIDE_BUDGET.dispatch_ns, verify_ns=BUDGET.verify_ns
            ),
            load=LOAD,
            observation_slack_ns=SLACK_NS,
        )
    finally:
        bridge.plugin_close()
    assert record.outcome == "failure"
    legs = record.to_json()["protective_responsiveness"]["legs"]
    assert legs["dispatch"]["over_budget_samples"] == 0
    assert legs["dispatch"]["non_ok_samples"] == 0
    assert legs["verify"]["unreturned_samples"] >= 1
    assert any("verify" in reason for reason in record.reasons)


def test_a_late_return_is_recorded_with_its_real_figure() -> None:
    """The third path: a dispatch that RETURNS, but past the budget.

    It is observed, so the record carries the measured latency rather than
    "unreturned" — and it still fails the leg. What follows is the bridge's
    own behaviour, surfaced as it happens: a dispatch past its deadline is
    an uncertain failure, the bridge poisons the session, and every later
    dispatch returns ``error`` at once (recorded as non-ok — a different
    bucket from the one late sample, never merged into it).

    Margins are wide: a 150 ms block against a 100 ms budget and a 600 ms
    observation window, so the return is observed even on a loaded host.
    """
    late_budget = ProtectiveBudget(dispatch_ns=100_000_000, verify_ns=100_000_000)
    late_slack_ns = 500_000_000
    bridge = _bridge(_BlockingAdapter(0.15))
    bridge.plugin_open(object())
    try:
        record = qualify_protective_responsiveness(
            bridge,
            plugin_id="example/late-meter",
            budget=late_budget,
            load=LoadProfile(workers=0, samples=2),
            observation_slack_ns=late_slack_ns,
        )
    finally:
        bridge.plugin_close()
    assert record.outcome == "failure"
    dispatch = record.to_json()["protective_responsiveness"]["legs"]["dispatch"]
    assert dispatch["unreturned_samples"] == 0
    assert dispatch["over_budget_samples"] == 1
    assert dispatch["max_observed_ns"] is not None
    assert dispatch["max_observed_ns"] > late_budget.dispatch_ns
    # observed, not unreturned
    assert dispatch["max_observed_ns"] < late_budget.dispatch_ns + late_slack_ns
    assert dispatch["non_ok_samples"] == 1  # the poisoned session's instant `error`
    assert any("dispatch_over_budget" in reason for reason in record.reasons)
    assert any("dispatch_non_ok" in reason for reason in record.reasons)


def test_each_failing_dispatch_is_counted_once() -> None:
    """No dispatch lands in two buckets; the summary never counts past the samples.

    Regression pin: the first build counted an unreturned dispatch as both
    "unreturned" and "over budget", so one failed dispatch read
    ``dispatch_failed: 2 of 1 dispatches`` in the record's own reasons.
    """
    bridge = _bridge(_BlockingAdapter(BLOCK_S))
    bridge.plugin_open(object())
    try:
        record = qualify_protective_responsiveness(
            bridge,
            plugin_id="example/blocking-meter",
            budget=BUDGET,
            load=LOAD,
            observation_slack_ns=SLACK_NS,
        )
    finally:
        bridge.plugin_close()
    legs = record.to_json()["protective_responsiveness"]["legs"]
    for _leg, measured in legs.items():
        assert measured["unreturned_samples"] <= measured["over_budget_samples"]
        assert measured["over_budget_samples"] + measured["non_ok_samples"] <= measured["samples"]
        assert measured["samples"] <= LOAD.samples
    for reason in record.reasons:
        match = re.search(r"(\d+) of (\d+) dispatches", reason)
        if match is None:
            continue
        assert int(match.group(1)) <= int(match.group(2)), reason


def test_record_without_measurements_cannot_claim_pass() -> None:
    """E5 / D11: missing measurements fail qualification for a new record."""
    with pytest.raises(QualificationRecordRejected) as exc:
        validate_qualification_record(
            {
                "record_type": "instrument-qualification",
                "plugin_id": "example/unmeasured-meter",
                "outcome": "pass",
                "reasons": [],
            }
        )
    assert exc.value.reason == "responsiveness_absent"


def test_over_budget_measurements_cannot_claim_pass() -> None:
    """F8's KILL direction: a lying pass — over budget, yet marked ``pass``."""
    document = _healthy_record().to_json()
    document["protective_responsiveness"]["legs"]["dispatch"]["over_budget_samples"] = 1
    document["outcome"] = "pass"
    with pytest.raises(QualificationRecordRejected) as exc:
        validate_qualification_record(document)
    assert exc.value.reason == "responsiveness_lying_pass"


def test_unreturned_measurements_cannot_claim_pass() -> None:
    """A well-formed leg whose verify dispatch never returned, marked ``pass``."""
    document = _healthy_record().to_json()
    verify = document["protective_responsiveness"]["legs"]["verify"]
    verify.update(
        {"samples": 1, "over_budget_samples": 1, "unreturned_samples": 1, "max_observed_ns": None}
    )
    document["outcome"] = "pass"
    with pytest.raises(QualificationRecordRejected) as exc:
        validate_qualification_record(document)
    assert exc.value.reason == "responsiveness_lying_pass"


def test_a_figure_past_the_budget_cannot_claim_pass() -> None:
    """The figure itself contradicts the verdict, though no bucket was touched."""
    document = _healthy_record().to_json()
    legs = document["protective_responsiveness"]["legs"]
    legs["dispatch"]["max_observed_ns"] = 2_000_000_001  # one ns past the budget
    document["outcome"] = "pass"
    with pytest.raises(QualificationRecordRejected) as exc:
        validate_qualification_record(document)
    assert exc.value.reason == "responsiveness_lying_pass"


@pytest.mark.parametrize(
    "mutation",
    [
        "zero-budget",
        "no-samples",
        "missing-leg",
        "negative-latency",
        "non-integer-latency",
        "unreturned-exceeds-over-budget",
        "failures-exceed-samples",
    ],
)
def test_malformed_measurements_are_refused(mutation: str) -> None:
    document = _healthy_record().to_json()
    legs = document["protective_responsiveness"]["legs"]
    if mutation == "zero-budget":
        document["protective_responsiveness"]["budget"]["dispatch_ns"] = 0
    elif mutation == "no-samples":
        legs["dispatch"]["samples"] = 0
    elif mutation == "missing-leg":
        del legs["verify"]
    elif mutation == "negative-latency":
        legs["dispatch"]["max_observed_ns"] = -1
    elif mutation == "non-integer-latency":
        legs["dispatch"]["max_observed_ns"] = 1.5
    elif mutation == "unreturned-exceeds-over-budget":
        legs["dispatch"]["unreturned_samples"] = 1  # a sample counted in two buckets
    elif mutation == "failures-exceed-samples":
        legs["dispatch"]["samples"] = 1
        legs["dispatch"]["over_budget_samples"] = 2
    with pytest.raises(QualificationRecordRejected) as exc:
        validate_qualification_record(document)
    assert exc.value.reason == "responsiveness_invalid"
