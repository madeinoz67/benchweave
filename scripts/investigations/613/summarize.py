"""Issue #613 (ADR 0613) record summariser: per-row verdict tables, rate
intervals and timing summaries from the measurement's records.

author: Stephen Eaton

    python summarize.py <runs-dir> [<runs-dir> ...] [--markdown out.md] [--json out.json]

Each runs directory is one measurement (``records.jsonl`` and
``environment.json`` from ``measure.py``). Every count is read from the
records; nothing is recomputed from a summary line.

Three counts never share a cell, as the evidence contract asks:

- ``failed`` — the test's call phase failed (the assertion or exception).
- ``phase_error`` — setup or teardown failed and the call phase did not.
- ``infrastructure_error`` — the execution produced no verdict for the
  test: the gate wrapper failed, no junitxml, no probe record, a runner
  timeout, or a load generator reached its ceiling.

A failure rate is reported with a one-sided 95% upper bound (exact
binomial). Zero failures in ``n`` executions is an observation with a
denominator, not a zero rate.

The measurement matrix is fixed (``ROWS`` x ``CONDITIONS``), so a cell with
zero attempts is a dropped arm, never an optional one: the Markdown names it
and the exit is non-zero (issue #704). A probe run directory carries
``probe.json`` with ``{"kind": "probe"}``; its structural zeros are expected,
and a missing, unreadable or wrong-kind marker never exempts a lost arm.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROWS: dict[int, str] = {1: "evidence_gap", 2: "r15", 3: "l11", 4: "ui_abort"}
CONDITIONS = ("baseline", "loaded")
PROBE_MARKER = "probe.json"
PROBE_MARKER_KIND = "probe"
VERDICTS = ("passed", "failed", "phase_error", "infrastructure_error", "skipped")
HEADER = (
    "| Row | Condition | Attempted | Passed | Failed | Phase error | Infra error | "
    "Failure rate (95% upper) | Test time median / p95 / max (s) |"
)
RULE = "|---|---|---|---|---|---|---|---|---|"


def upper_bound(failures: int, tried: int, alpha: float = 0.05) -> float | None:
    """One-sided exact upper bound on the failure probability: the smallest
    ``p`` for which ``P(X <= failures)`` is at most ``alpha``."""
    if tried <= 0:
        return None
    if failures >= tried:
        return 1.0

    def cdf(p: float) -> float:
        return sum(math.comb(tried, k) * p**k * (1 - p) ** (tried - k) for k in range(failures + 1))

    low, high = 0.0, 1.0
    for _ in range(200):
        mid = (low + high) / 2
        if cdf(mid) > alpha:
            low = mid
        else:
            high = mid
    return high


def stats(values: Iterable[Any]) -> dict[str, Any]:
    clean = sorted(v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool))
    if not clean:
        return {}
    return {
        "n": len(clean),
        "min": round(clean[0], 3),
        "median": round(statistics.median(clean), 3),
        "p95": round(clean[min(len(clean) - 1, int(0.95 * len(clean)))], 3),
        "max": round(clean[-1], 3),
    }


def dig(node: Any, *path: Any) -> Any:
    """Walk nested dicts (by key) and lists (by index); ``None`` off the path."""
    for key in path:
        if isinstance(node, dict):
            node = node.get(key)
        elif isinstance(node, list) and isinstance(key, int) and -len(node) <= key < len(node):
            node = node[key]
        else:
            return None
    return node


def load(runs_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    env = json.loads((runs_dir / "environment.json").read_text(encoding="utf-8"))
    records = []
    for line in (runs_dir / "records.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return env, records


def is_probe_run(runs_dir: Path) -> bool:
    """True iff the run directory carries the probe marker.

    A probe run is a targeted causal probe: its fixed matrix is not expected
    to be complete, so a structural zero is not a lost arm. The marker is
    ``probe.json`` with ``{"kind": "probe"}``. A missing, unreadable or
    wrong-kind marker reads as a measurement run, so a broken marker can
    never silently exempt a dropped arm (issue #704).
    """
    marker = runs_dir / PROBE_MARKER
    if not marker.is_file():
        return False
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("kind") == PROBE_MARKER_KIND


def missing_arms(summary: dict[str, Any]) -> list[str]:
    """The fixed-matrix cells with zero attempts that were dropped."""
    return [key for key, entry in summary["rows"].items() if not entry["attempted"]]


# --- row 3: the cross-process timeline -------------------------------------------


def _cli_exit(exit_: dict[str, Any] | None) -> str:
    if not exit_:
        return "untraced"
    if exit_.get("raised"):
        return f"raised {str(exit_['raised']).split(':', 1)[0][:70]}"
    return (
        f"returned stopped={exit_.get('stopped')} mode={exit_.get('mode')} note={exit_.get('note')}"
    )


def row3_view(record: dict[str, Any]) -> dict[str, Any]:
    traces = record.get("child_traces") or []
    clis: dict[int, dict[str, Any]] = {}
    for row in traces:
        if row.get("role") != "cli":
            continue
        cli = clis.setdefault(row["pid"], {"probes": [], "exit": None})
        event = row.get("ev")
        if event == "cli_stop_enter":
            cli["protective"] = bool(row.get("protective"))
        elif event == "stop_request":
            cli["request_at"] = row.get("t_in")
        elif event == "identity":
            cli["identity"] = row.get("verdict")
        elif event == "hold_probe":
            t_in = row.get("t_in")
            cli["probes"].append(
                {
                    "t_in": t_in,
                    "dur_us": round((row["w"] - t_in) / 1e3, 1) if t_in else None,
                    "held": bool(row.get("held")),
                }
            )
        elif event == "cli_stop_exit":
            cli["exit"] = {
                "raised": (row.get("raised") or "")[:160] or None,
                "stopped": row.get("stopped"),
                "mode": row.get("mode"),
                "note": bool(row.get("note")),
            }
    plain = next((c for c in clis.values() if c.get("protective") is False), None)
    protective = next((c for c in clis.values() if c.get("protective") is True), None)
    verdicts = [r for r in traces if r.get("ev") == "verdict_write"]
    decides = [r for r in traces if r.get("ev") == "decide"]
    view: dict[str, Any] = {
        "n_clis_traced": len(clis),
        "first_decision": (
            {"mode": decides[0].get("mode"), "trigger": decides[0].get("trigger")}
            if decides
            else None
        ),
        "first_verdict": (
            {"status": verdicts[0].get("status"), "mode": verdicts[0].get("mode")}
            if verdicts
            else None
        ),
        "verdict_sequence": [f"{v.get('status')}/{v.get('mode')}" for v in verdicts],
        "plain_exit": plain["exit"] if plain else None,
        "protective_exit": protective["exit"] if protective else None,
        "identity_verdicts": sorted(
            {str(c.get("identity")) for c in clis.values() if c.get("identity")}
        ),
    }
    if plain and protective and plain.get("request_at") and protective.get("request_at"):
        view["request_written_first"] = (
            "plain" if plain["request_at"] < protective["request_at"] else "protective"
        )
    # The post-exit probe is each CLI's last hold probe after the daemon's release.
    release = [r for r in traces if r.get("ev") == "hold_release"]
    last = []
    for cli in (plain, protective):
        probes = [p for p in (cli or {}).get("probes", []) if p["t_in"]]
        if release:
            probes = [p for p in probes if p["t_in"] >= release[0]["t_in"]]
        if probes:
            last.append(probes[-1])
    view["post_exit_probe_held"] = [p["held"] for p in last]
    duration = max((p["dur_us"] or 0) for p in last) if last else None
    view["max_probe_duration_us"] = duration
    if len(last) == 2:
        gap = round(abs(last[0]["t_in"] - last[1]["t_in"]) / 1e6, 3)
        view["post_exit_probe_gap_ms"] = gap
        # Positive: the earlier probe had released the lock before the later
        # one arrived. Negative: they overlapped and the later one read held.
        view["post_exit_probe_margin_ms"] = round(gap - duration / 1000, 3) if duration else None
    view["false_held_probes"] = sum(1 for p in last if p["held"])
    view["hold_desync_raised"] = any(
        "hold_desync" in (((c or {}).get("exit") or {}).get("raised") or "")
        for c in (plain, protective)
    )
    return view


# --- per-row boundary summaries --------------------------------------------------


def boundaries(records: list[dict[str, Any]], row: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if row == 1:
        out["retention_attempts"] = stats(
            dig(r, "boundaries", "retention_attempts") for r in records
        )
        out["retention_rejections"] = stats(
            dig(r, "boundaries", "retention_rejections") for r in records
        )
        out["executions_where_quota_never_reached"] = sum(
            1 for r in records if not dig(r, "boundaries", "retention_rejections")
        )
        out["executions_where_gap_was_appended"] = sum(
            1 for r in records if dig(r, "boundaries", "ordering", "gap_appended_ms") is not None
        )
        out["gap_after_terminal_projection_ms"] = stats(
            dig(r, "boundaries", "ordering", "gap_after_terminal_projection_ms") for r in records
        )
        out["gap_after_terminal_first_visible_ms"] = stats(
            dig(r, "boundaries", "ordering", "gap_after_terminal_visible_ms") for r in records
        )
        # The test pages the bench stream one event at a time (its page limit
        # is clamped to 1), so "saw the gap" is over all of its reads.
        saw, first_minus_gap = [], []
        for r in records:
            gap_at = dig(r, "boundaries", "ordering", "gap_appended_ms")
            reads = [
                read
                for read in (dig(r, "boundaries", "ordering", "bench_reads") or [])
                if gap_at is not None
            ]
            saw.append(any("evidence_gap" in (read.get("kinds") or []) for read in reads))
            if reads:
                first_minus_gap.append(reads[0].get("t_in", 0) - gap_at)
        out["test_reads_saw_gap"] = dict(Counter(str(v) for v in saw))
        out["first_bench_read_minus_gap_ms"] = stats(first_minus_gap)
    elif row == 2:
        out["dispatch_max_dur_ms"] = stats(
            dig(r, "boundaries", "dispatches", "max_dur_ms") for r in records
        )
        out["dispatch_median_dur_ms"] = stats(
            dig(r, "boundaries", "dispatches", "median_dur_ms") for r in records
        )
        out["dispatch_min_margin_ms"] = stats(
            dig(r, "boundaries", "dispatches", "min_margin_ms") for r in records
        )
        out["executions_with_over_budget_dispatch"] = sum(
            1 for r in records if dig(r, "boundaries", "dispatches", "over_budget")
        )
        out["executions_with_poisoned_bridge"] = sum(
            1 for r in records if dig(r, "boundaries", "dispatches", "poisoned_after")
        )
        out["protection_dur_ms"] = stats(
            dig(r, "boundaries", "protection", 0, "dur") for r in records
        )
        out["protection_safe_state"] = dict(
            Counter(str(dig(r, "boundaries", "protection", 0, "safe_state")) for r in records)
        )
        out["terminal_outcomes_at_rest"] = dict(
            Counter(
                str(dig(run, "terminal_json", "outcome"))
                for r in records
                for run in (dig(r, "post_hoc", "databases", "state.db", "runs") or [])
            )
        )
        out["subscribe_refused_logged"] = sum(
            1
            for r in records
            if any(
                "stream_subscribe_refused" in (line.get("msg") or "") for line in r.get("logs", [])
            )
        )
        out["other_warning_log_lines"] = dict(
            Counter(
                (line.get("msg") or "")[:90]
                for r in records
                for line in r.get("logs", [])
                if "stream_subscribe_refused" not in (line.get("msg") or "")
                and "declarative_fallback" not in (line.get("msg") or "")
            )
        )
    elif row == 3:
        views = [row3_view(r) for r in records]
        out["request_written_first"] = dict(
            Counter(str(v.get("request_written_first")) for v in views)
        )
        out["first_verdict"] = dict(
            Counter(
                f"{(v.get('first_verdict') or {}).get('status')}/"
                f"{(v.get('first_verdict') or {}).get('mode')}"
                for v in views
            )
        )
        out["plain_cli"] = dict(Counter(_cli_exit(v.get("plain_exit")) for v in views))
        out["protective_cli"] = dict(Counter(_cli_exit(v.get("protective_exit")) for v in views))
        out["identity_verdicts"] = dict(
            Counter(",".join(v.get("identity_verdicts") or []) for v in views)
        )
        out["post_exit_probe_gap_ms"] = stats(v.get("post_exit_probe_gap_ms") for v in views)
        out["max_probe_duration_us"] = stats(v.get("max_probe_duration_us") for v in views)
        out["post_exit_probe_margin_ms"] = stats(v.get("post_exit_probe_margin_ms") for v in views)
        out["executions_with_overlapping_post_exit_probes"] = sum(
            1 for v in views if (v.get("post_exit_probe_margin_ms") or 1) <= 0
        )
        out["post_exit_probes_answered_held"] = sum(v.get("false_held_probes", 0) for v in views)
        out["hold_desync_raised"] = sum(1 for v in views if v.get("hold_desync_raised"))
        out["runs_body_outcome_at_rest"] = dict(
            Counter(
                str(dig(run, "terminal_json", "body_outcome"))
                for r in records
                for run in (dig(r, "post_hoc", "databases", "state.sqlite", "runs") or [])
            )
        )
    elif row == 4:
        out["abort_to_deregister_ms"] = stats(
            dig(r, "boundaries", "bridge", "abort_to_deregister_ms") for r in records
        )
        out["abort_to_server_connection_lost_ms"] = stats(
            dig(r, "boundaries", "bridge", "abort_to_server_connection_lost_ms") for r in records
        )
        out["executions_deregistered_after_5s_budget"] = sum(
            1
            for r in records
            if (dig(r, "boundaries", "bridge", "abort_to_deregister_ms") or 0) > 5000
        )
        out["last_bridge_benches_result"] = dict(
            Counter(
                str(dig(r, "boundaries", "bridge", "last_bridge_benches", "held")) for r in records
            )
        )
        out["reconnect_registers_refused"] = sum(
            1
            for r in records
            for event in (dig(r, "boundaries", "bridge", "registers") or [])
            if event.get("raised")
        )
    return out


def compact(record: dict[str, Any]) -> dict[str, Any]:
    """One execution under the ADR's evidence contract, small enough to keep
    every execution in the repository. The full record (events, cross-process
    traces, post-hoc reads, captured output) stays in the raw run output,
    digest-listed beside these lines."""
    profile = record.get("load_profile") or {}
    elapsed = record.get("elapsed") or {}
    row = record.get("row")
    out: dict[str, Any] = {
        "trial_id": record.get("trial_id"),
        "row": row,
        "test_id": record.get("test_id"),
        "git_sha": record.get("git_sha"),
        "sdk_pin": (record.get("sdk_pin") or {}).get("gitlink"),
        "venue": record.get("venue"),
        "os": (record.get("os") or {}).get("platform"),
        "image": record.get("image"),
        "cpu_capacity": (record.get("hardware") or {}).get("effective_cpu_capacity"),
        "python": (record.get("python") or {}).get("project_env"),
        "lockfile_sha256": (record.get("lockfile") or {}).get("sha256"),
        "selection": record.get("selection")
        or "PYTEST_PLUGINS=bw613_probe uv run pytest --junitxml=<gate log> <row> -m 'not browser'",
        "worker_count": record.get("worker_count"),
        "condition": profile.get("condition"),
        "generators": profile.get("generators"),
        "generator_max_seconds_each": (profile.get("generator_ceiling") or {}).get(
            "max_seconds_each"
        ),
        "generator_stopped_by": profile.get("generator_stopped_by"),
        "host_loadavg_1min_before": dig(profile, "host_loadavg_before", 0),
        "gates_wall_s": elapsed.get("gates_wall_s"),
        "test_time_s": elapsed.get("test_case_time_s"),
        "outcome": record.get("outcome"),
        "failure_signature": record.get("failure_signature") or None,
        "interventions": record.get("interventions"),
    }
    boundaries = record.get("boundaries") or {}
    ordering = boundaries.get("ordering") or {}
    if row == 1:
        reads = [
            read
            for read in (ordering.get("bench_reads") or [])
            if ordering.get("gap_appended_ms") is not None
        ]
        out["observations"] = {
            "retention_attempts": boundaries.get("retention_attempts"),
            "retention_rejections": boundaries.get("retention_rejections"),
            "quota": 10,
            "gap_appended": ordering.get("gap_appended_ms") is not None,
            "gap_after_terminal_projection_ms": ordering.get("gap_after_terminal_projection_ms"),
            "gap_after_terminal_first_visible_ms": ordering.get("gap_after_terminal_visible_ms"),
            "test_reads_saw_gap": any(
                "evidence_gap" in (read.get("kinds") or []) for read in reads
            ),
        }
    elif row == 2:
        dispatches = boundaries.get("dispatches") or {}
        protection = dig(boundaries, "protection", 0) or {}
        out["observations"] = {
            "subscribe_refused_logged": any(
                "stream_subscribe_refused" in (line.get("msg") or "")
                for line in record.get("logs") or []
            ),
            "dispatch_max_dur_ms": dispatches.get("max_dur_ms"),
            "dispatch_min_margin_ms": dispatches.get("min_margin_ms"),
            "over_budget_dispatches": len(dispatches.get("over_budget") or []),
            "bridge_poisoned": dispatches.get("poisoned_after"),
            "protection_dur_ms": protection.get("dur"),
            "protection_safe_state": protection.get("safe_state"),
            "protection_reasons": protection.get("reasons"),
            "terminal": [
                run.get("terminal_json")
                for run in dig(record, "post_hoc", "databases", "state.db", "runs") or []
            ],
        }
    elif row == 3:
        view = row3_view(record)
        out["observations"] = {
            "request_written_first": view.get("request_written_first"),
            "first_verdict": view.get("first_verdict"),
            "plain_cli": _cli_exit(view.get("plain_exit")),
            "protective_cli": _cli_exit(view.get("protective_exit")),
            "identity_verdicts": view.get("identity_verdicts"),
            "post_exit_probe_gap_ms": view.get("post_exit_probe_gap_ms"),
            "max_post_exit_probe_duration_us": view.get("max_probe_duration_us"),
            "flock_busy_events": sum(
                1 for row_ in record.get("child_traces") or [] if row_.get("ev") == "flock_busy"
            ),
            "hold_desync_raised": view.get("hold_desync_raised"),
            "terminal_body_outcome": [
                dig(run, "terminal_json", "body_outcome")
                for run in dig(record, "post_hoc", "databases", "state.sqlite", "runs") or []
            ],
        }
    elif row == 4:
        bridge = boundaries.get("bridge") or {}
        abort_at = dig(bridge, "client_stream_closes", 0, "t_in") or 0

        def stamp(event: dict[str, Any]) -> str:
            at = round(event.get("t_in", event.get("t", 0)) - abort_at, 1)
            raised = f":{event['raised']}" if event.get("raised") else ""
            return f"{event.get('ev')}@{at}{raised}"

        out["observations"] = {
            "abort_to_server_connection_lost_ms": bridge.get("abort_to_server_connection_lost_ms"),
            "abort_to_deregister_ms": bridge.get("abort_to_deregister_ms"),
            "deregistered_after_5s_budget": (bridge.get("abort_to_deregister_ms") or 0) > 5000,
            "last_bridge_benches": dig(bridge, "last_bridge_benches", "held"),
            "reconnect_registers_refused": any(
                event.get("raised") for event in bridge.get("registers") or []
            ),
            "after_abort": [stamp(event) for event in bridge.get("after_abort") or []],
        }
    return out


def summarize(
    env: dict[str, Any], records: list[dict[str, Any]], *, probe: bool = False
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "venue": env.get("venue"),
        "image": env.get("image"),
        "probe": probe,
        "rows": {},
    }
    for row in ROWS:
        for condition in CONDITIONS:
            subset = [
                r
                for r in records
                if r["row"] == row and r["load_profile"]["condition"] == condition
            ]
            verdicts = Counter(r["outcome"] for r in subset)
            failed = sum(verdicts.get(v, 0) for v in ("failed", "phase_error"))
            out["rows"][f"row{row}-{condition}"] = {
                "attempted": len(subset),
                "verdicts": {v: verdicts.get(v, 0) for v in VERDICTS},
                "failure_rate_upper_95": upper_bound(failed, len(subset)),
                "test_case_time_s": stats(dig(r, "elapsed", "test_case_time_s") for r in subset),
                "gates_wall_s": stats(dig(r, "elapsed", "gates_wall_s") for r in subset),
                "child_cpu_s": stats(
                    (dig(r, "elapsed", "child_user_cpu_s") or 0)
                    + (dig(r, "elapsed", "child_sys_cpu_s") or 0)
                    for r in subset
                ),
                "failure_signature_classes": dict(
                    Counter(
                        r["failure_signature_class"] for r in subset if r["outcome"] != "passed"
                    )
                ),
                "host_loadavg_before_1min": stats(
                    dig(r, "load_profile", "host_loadavg_before", 0) for r in subset
                ),
                "generators": sorted({str(dig(r, "load_profile", "generators")) for r in subset}),
                "generator_stopped_by": dict(
                    Counter(
                        ",".join(dig(r, "load_profile", "generator_stopped_by") or ["n/a"])
                        for r in subset
                    )
                ),
                "boundaries": boundaries(subset, row),
            }
    return out


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


def markdown(summaries: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for summary in summaries:
        lines += [
            f"## Venue: {summary['venue']}",
            "",
            f"Image: `{summary['image']}`",
            "",
            HEADER,
            RULE,
        ]
        for key, entry in summary["rows"].items():
            if not entry["attempted"]:
                continue
            v, t = entry["verdicts"], entry["test_case_time_s"]
            rate = (
                f"{v['failed'] + v['phase_error']}/{entry['attempted']} "
                f"(upper bound {_pct(entry['failure_rate_upper_95'])})"
            )
            row, condition = key.split("-")
            lines.append(
                f"| {row} | {condition} | {entry['attempted']} | {v['passed']} | {v['failed']} | "
                f"{v['phase_error']} | {v['infrastructure_error']} | {rate} | "
                f"{t.get('median', '-')} / {t.get('p95', '-')} / {t.get('max', '-')} |"
            )
        missing = [] if summary.get("probe") else missing_arms(summary)
        if missing:
            lines.append("")
            lines.append("**Missing arms (zero attempts):**")
            for key in missing:
                label, condition = key.split("-")
                lines.append(
                    f"- MISSING ARM: `{key}` "
                    f"(row {label.removeprefix('row')}, condition {condition})"
                )
        lines.append("")
        for key, entry in summary["rows"].items():
            for signature, count in entry["failure_signature_classes"].items():
                lines.append(f"- {key}: {count} x `{signature}`")
        if any(entry["failure_signature_classes"] for entry in summary["rows"].values()):
            lines.append("")
        for key, entry in summary["rows"].items():
            if not entry["attempted"]:
                continue
            lines.append(f"**{key} boundary observations:**")
            lines.append("")
            for name, value in entry["boundaries"].items():
                lines.append(f"- {name}: `{json.dumps(value, sort_keys=True)}`")
            lines.append("")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--markdown", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument(
        "--compact",
        type=Path,
        default=None,
        help="write one line per execution under the evidence contract (all runs)",
    )
    args = parser.parse_args(argv)
    summaries = []
    lines: list[str] = []
    dropped_arms = False
    for runs_dir in args.runs:
        env, records = load(runs_dir)
        probe = is_probe_run(runs_dir)
        summary = summarize(env, records, probe=probe)
        summaries.append(summary)
        if not probe and missing_arms(summary):
            dropped_arms = True
        lines += [json.dumps(compact(record), sort_keys=True) for record in records]
    if args.compact:
        args.compact.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps(summaries, indent=2, sort_keys=True), encoding="utf-8")
    text = markdown(summaries)
    if args.markdown:
        args.markdown.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 1 if dropped_arms else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
