"""Issue #613 (ADR 0613) measurement runner: matched baseline and loaded
executions of the four ledger rows, one evidence record per execution.

author: Stephen Eaton

Run lane (never a CI gate). From the repository or worktree root:

    UV_PROJECT_ENVIRONMENT=venv uv run python scripts/investigations/613/measure.py \\
        --venue macos-host --out /path/to/runs --n 30

Each execution is one invocation of the existing gates entry point with the
locked environment::

    uv run python scripts/gate.py --fast --only pytest -p bw613_probe <row node id>

so the verdict is the gate's exit code and its junitxml, never a summary
line. Blocks interleave the conditions: block ``i`` runs every row once per
condition, baseline first, so a row's baseline and loaded executions are
close in time and share whatever the host was doing otherwise.

The loaded condition keeps the worker count (one) and adds one busy process
per effective CPU. Both conditions run the gates command at the same ``nice``
value, and the generators run at that value too, so the two conditions differ
in exactly one thing: the generators.

Outputs, under ``--out``:

- ``records.jsonl`` — one evidence record per execution (the contract).
- ``environment.json`` — the venue block every record cites.
- ``summary.json`` — per row and condition: attempted, failed, infrastructure
  errors and phase errors as separate counts, with elapsed-time statistics.
- ``trials/<trial>/`` — the gates log, the junitxml and the plugin's raw
  record for one execution.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import resource
import shutil
import signal
import statistics
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
GATE = REPO / "scripts" / "gate.py"

ROWS: dict[int, str] = {
    1: "tests/integration/test_event_recovery.py::test_evidence_storage_failure_emits_evidence_gap",
    2: "tests/integration/test_run_activation.py::test_r15_fast_bench_signal_degrades_loudly",
    3: "tests/cli/test_lifecycle.py::test_l11_two_concurrent_stops_one_action_truthful_reports",
    4: "tests/interfaces_ui/test_ui_stream.py::test_abort_deregisters_and_the_pair_starts_clean",
}
ROW_SHORT = {1: "evidence_gap", 2: "r15", 3: "l11", 4: "ui_abort"}
CONDITIONS = ("baseline", "loaded")
#: The loaded condition's two ceilings. Never more generators than this,
#: whatever the CPU count.
GENERATOR_COUNT_CEILING = 16
#: Each generator's wall-clock ceiling. This is a BACKSTOP, not the working
#: stop: the stop file ends a loaded block, and a block here runs for tens of
#: seconds, so this covers a whole block several times over and exists only
#: so that a runner which dies hard cannot leave a generator spinning. An
#: execution that outlives it is classed as an infrastructure error, never
#: as a loaded result (see ``_mark_unloaded``). A block is the unit the
#: generators span, so the ceiling follows the selection: in the gates
#: selection one block is a whole replay of CI's test step (four to five
#: minutes where it was measured), and the first attempt at that venue
#: outlived the 180 s isolated ceiling and was classed accordingly.
GENERATOR_MAX_SECONDS = 180.0
GATES_GENERATOR_MAX_SECONDS = 1800.0
MEASURED_PATHS = (
    "src",
    "tests",
    "fixtures",
    "standards",
    "scripts/gate.py",
    "pyproject.toml",
    "uv.lock",
)


def _sanitize_text(text: str, home: str, repo: str) -> str:
    """Strip what identifies the machine or the account: home and checkout
    paths, the account name in pytest's temp root, the per-user temp root
    (also where a probe already truncated a path, so only a fragment of
    that root is left)."""
    text = text.replace(repo, "<repo>").replace(home, "~")
    text = re.sub(r"pytest-of-[^/\s'\"]+", "pytest-of-<user>", text)
    text = re.sub(r"(/private)?/var/folders/[^\s'\"]*?/T/", "<tmp>/", text)
    text = re.sub(r"(?<=/)[^/\s'\"]+/pytest-of-<user>/", "pytest-of-<user>/", text)
    text = re.sub(r"[^\s'\"]*/var/folders/[^\s'\"]*", "<tmp>", text)
    return text


def _sanitize(value: Any, home: str, repo: str) -> Any:
    if isinstance(value, str):
        return _sanitize_text(value, home, repo)
    if isinstance(value, dict):
        return {k: _sanitize(v, home, repo) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(v, home, repo) for v in value]
    return value


def _run(args: list[str], cwd: Path = REPO, timeout: int = 120) -> tuple[int, str]:
    done = subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False
    )
    return done.returncode, (done.stdout + done.stderr).strip()


def _read(path: Path, default: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return default


def _cpu_model() -> str:
    if platform.system() == "Darwin":
        code, out = _run(["sysctl", "-n", "machdep.cpu.brand_string"], timeout=20)
        return out if code == 0 else ""
    for line in _read(Path("/proc/cpuinfo")).splitlines():
        if line.lower().startswith(("model name", "hardware")):
            return line.split(":", 1)[1].strip()
    return ""


def _effective_cpus() -> tuple[int, str]:
    """Logical CPUs the process may run on, and how the number was derived."""
    try:
        affinity = len(os.sched_getaffinity(0))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        affinity = 0
    count = os.cpu_count() or 0
    basis = "os.sched_getaffinity" if affinity else "os.cpu_count"
    value = affinity or count
    quota = _read(Path("/sys/fs/cgroup/cpu.max")).split()
    if len(quota) == 2 and quota[0] != "max":
        return max(1, int(int(quota[0]) / int(quota[1]))), f"cgroup cpu.max {quota[0]}/{quota[1]}"
    return value, basis


def _container_image() -> str:
    for hint in ("/.dockerenv", "/run/.containerenv"):
        if Path(hint).exists():
            return "container (no image label available)"
    return "bare host, no container image"


def environment(venue: str, image: str | None, base: str) -> dict[str, Any]:
    cpus, basis = _effective_cpus()
    lock = (REPO / "uv.lock").read_bytes()
    home = str(Path.home())
    code, status = _run(["git", "status", "--porcelain", "--untracked-files=no"])
    tracked_clean = code == 0 and status == ""
    _, base_sha = _run(["git", "rev-parse", base])
    diff_code, _ = _run(["git", "diff", "--quiet", base_sha, "--", *MEASURED_PATHS])
    _, gitlink = _run(["git", "rev-parse", "HEAD:packages/sdk"])
    declared = re.search(r"^\s*pin\s*=\s*(\S+)", _read(REPO / ".gitmodules"), re.MULTILINE)
    _, uv_version = _run(["uv", "--version"])
    try:
        mem = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        memory_gib = round(mem / (1 << 30), 1)
    except (ValueError, OSError, AttributeError):
        memory_gib = None
    return {
        "schema": "bw613-environment/1",
        "venue": venue,
        "image": image or _container_image(),
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "platform": platform.platform(),
            "os_release": next(
                (
                    line.split("=", 1)[1].strip('"')
                    for line in _read(Path("/etc/os-release")).splitlines()
                    if line.startswith("PRETTY_NAME=")
                ),
                "",
            ),
        },
        "hardware": {
            "cpu_model": _cpu_model(),
            "effective_cpu_capacity": cpus,
            "capacity_basis": basis,
            "memory_gib": memory_gib,
        },
        "python": {
            "runner": sys.version.split()[0],
            "project_env": _project_python_version(),
        },
        "uv": uv_version,
        "lockfile": {
            "path": "uv.lock",
            "sha256": hashlib.sha256(lock).hexdigest(),
            "revision": int(
                re.search(r"^revision\s*=\s*(\d+)", lock.decode("utf-8"), re.MULTILINE).group(1)  # type: ignore[union-attr]
            ),
        },
        "git": {
            "sha": _run(["git", "rev-parse", "HEAD"])[1],
            "branch": _run(["git", "branch", "--show-current"])[1],
            "tracked_tree_clean": tracked_clean,
            "tracked_status": _sanitize_text(status, home, str(REPO)) if status else "",
            "measured_paths": list(MEASURED_PATHS),
            "measured_paths_match_base": diff_code == 0,
            "base": base,
            "base_sha": base_sha,
        },
        "sdk_pin": {
            "gitlink": gitlink,
            "declared": declared.group(1) if declared else None,
            "checked_out": _run(["git", "rev-parse", "HEAD"], cwd=REPO / "packages" / "sdk")[1],
        },
        "harness": {
            dir_name: hashlib.sha256((HERE / dir_name).read_bytes()).hexdigest()
            for dir_name in sorted(p.name for p in HERE.glob("*.py"))
        },
        "recorded_wall": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def _project_python_version() -> str:
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT="venv")
    done = subprocess.run(
        ["uv", "run", "--locked", "python", "-c", "import sys; print(sys.version.split()[0])"],
        cwd=REPO,
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )
    return (
        done.stdout.strip() if done.returncode == 0 else f"unknown ({done.stderr.strip()[-200:]})"
    )


class Generators:
    """The loaded condition's CPU contention: one bounded process per
    effective CPU, capped at ``GENERATOR_COUNT_CEILING``.

    Two stops, and which one does the work matters. The STOP FILE is the
    working stop: ``__exit__`` touches it when the block's last execution
    has finished. The per-generator wall-clock ceiling is only a backstop
    for a runner that never gets that far; a generator that reaches it has
    outlived its usefulness and the executions it overlapped are invalid.
    Each generator is single-threaded."""

    def __init__(
        self, count: int, nice: int, trial_dir: Path, max_seconds: float = GENERATOR_MAX_SECONDS
    ) -> None:
        self.requested = max(0, count)
        self.count = min(self.requested, GENERATOR_COUNT_CEILING)
        self.max_seconds = max_seconds
        self.stop_file = trial_dir / "loadgen.stop"
        self.log = trial_dir / "loadgen.log"
        self.nice = nice
        self.procs: list[subprocess.Popen[str]] = []
        self.started_wall_ns = 0

    def __enter__(self) -> Generators:
        if self.count <= 0:
            return self
        self.stop_file.unlink(missing_ok=True)
        prefix = ["nice", "-n", str(self.nice)] if self.nice else []
        argv = [
            *prefix,
            sys.executable,
            str(HERE / "bw613_loadgen.py"),
            str(self.stop_file),
            "--max-seconds",
            str(self.max_seconds),
        ]
        with self.log.open("w") as log:
            self.started_wall_ns = time.time_ns()
            for _ in range(self.count):
                self.procs.append(
                    subprocess.Popen(
                        argv, stdout=log, stderr=subprocess.STDOUT, cwd=str(REPO), text=True
                    )
                )
        time.sleep(2.0)  # every generator is spinning before the first execution
        return self

    def stop(self) -> None:
        """The working stop: touch the stop file, wait for every generator to
        read it and print its line, kill any that is still alive after 10 s.
        Idempotent."""
        if not self.procs:
            return
        self.stop_file.touch()
        deadline = time.monotonic() + 10.0
        for proc in self.procs:
            remaining = max(0.1, deadline - time.monotonic())
            try:
                proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5.0)
        self.procs = []

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def rates(self) -> list[dict[str, Any]]:
        rows = []
        for line in _read(self.log).splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({"unparseable": line[:120]})
        return rows


def _loadavg() -> list[float]:
    try:
        return [round(v, 2) for v in os.getloadavg()]
    except OSError:
        return []


def _junit_counts(path: Path) -> dict[str, Any]:
    root = ET.parse(path).getroot()  # noqa: S314 - self-produced report
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    tests = failures = errors = skipped = 0
    cases: list[dict[str, Any]] = []
    for suite in suites:
        tests += int(suite.get("tests", 0))
        failures += int(suite.get("failures", 0))
        errors += int(suite.get("errors", 0))
        skipped += int(suite.get("skipped", 0))
    for case in root.iter("testcase"):
        entry: dict[str, Any] = {
            "classname": case.get("classname"),
            "name": case.get("name"),
            "time_s": float(case.get("time", 0.0)),
        }
        for kind in ("failure", "error", "skipped"):
            node = case.find(kind)
            if node is not None:
                entry[kind] = {
                    "type": node.get("type"),
                    "message": (node.get("message") or "")[:600],
                }
        cases.append(entry)
    return {
        "tests": tests,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "suite_time_s": round(sum(float(s.get("time", 0.0)) for s in suites), 3),
        "cases": cases,
    }


def _newest_gate_artifact(name: str, since_epoch_s: float) -> Path | None:
    """The gate wrapper's retained artifact this execution wrote: the
    newest ``name`` under ``.gate-logs`` with a modification time at or
    after the execution started."""
    newest: Path | None = None
    newest_mtime = 0.0
    for path in (REPO / ".gate-logs").glob(f"*/{name}"):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime >= since_epoch_s - 1 and mtime > newest_mtime:
            newest, newest_mtime = path, mtime
    return newest


def _parse_probe(text: str) -> dict[str, Any]:
    """``k=v,k=v`` as the runner passes it to ``BW613_PROBE``."""
    parsed: dict[str, Any] = {}
    for item in text.split(","):
        key, _, value = item.strip().partition("=")
        key, value = key.strip(), value.strip() or "1"
        if key:
            parsed[key] = int(value) if value.isdigit() else value
    return parsed


def _norm_signature(text: str) -> str:
    text = re.sub(r"run-[0-9a-f]{8,}", "run-<id>", text)
    text = re.sub(r"\b\d{3,}\b", "<n>", text)
    return text[:200]


def classify(
    exit_code: int, junit: dict[str, Any] | None, plugin: dict[str, Any] | None
) -> tuple[str, str]:
    """``(outcome, reason)``. Failure, infrastructure error and phase error
    never share a count."""
    if exit_code == 2:
        return "infrastructure_error", "gate wrapper usage error (exit 2)"
    if exit_code not in (0, 1):
        return "infrastructure_error", f"gate wrapper exit {exit_code}"
    if junit is None:
        return "infrastructure_error", "no junitxml written"
    if junit["tests"] != 1:
        return "infrastructure_error", f"junitxml carries {junit['tests']} testcases, expected 1"
    if plugin is None:
        return "infrastructure_error", "no probe record written"
    case = junit["cases"][0]
    phases = plugin.get("phases", {})
    if "skipped" in case:
        return "skipped", (case["skipped"].get("message") or "")[:200]
    if phases.get("call", {}).get("outcome") == "failed" or "failure" in case:
        failed = plugin.get("failures", {}).get("call", {})
        lines = failed.get("e_lines") or [case.get("failure", {}).get("message", "")]
        return "failed", f"{failed.get('path', '')}:{failed.get('lineno', '')} {lines[0]}"
    for phase in ("setup", "teardown"):
        if phases.get(phase, {}).get("outcome") == "failed" or "error" in case:
            failed = plugin.get("failures", {}).get(phase, {})
            lines = failed.get("e_lines") or [case.get("error", {}).get("message", "")]
            return "phase_error", f"{phase}: {lines[0] if lines else ''}"
    if exit_code != 0 or junit["failures"] or junit["errors"]:
        return "infrastructure_error", (
            f"exit {exit_code} with junit failures={junit['failures']} errors={junit['errors']}"
        )
    return "passed", ""


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _child_traces(trial_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted((trial_dir / "trace").glob("trace-*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
                row["file"] = path.name
                rows.append(row)
            except ValueError:
                rows.append({"ev": "unparseable", "file": path.name})
    rows.sort(key=lambda r: r.get("w", 0))
    return rows


_RUN_CACHE: dict[str, dict[str, Any]] = {}


def _kill_session(pgid: int) -> bool:
    """SIGKILL the session this runner started (its leader's pid is the
    pgid), and only that one: whatever is still in it is a leaked xdist
    worker, a test daemon or the gate wrapper. True when there was
    something to kill."""
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    return True


def _run_gates(
    args: argparse.Namespace,
    trial: str,
    trial_dir: Path,
    whole_selection: bool,
    row: int,
) -> dict[str, Any]:
    """Run the gates entry point once and keep everything it produced. In the
    ``gates`` selection this is CI's own test step (``gate.py --full``: the
    whole gates selection under pytest-xdist ``-n auto``); in the isolated
    selection it is the one row."""
    home, repo = str(Path.home()), str(REPO)

    env = dict(os.environ)
    env.pop("PYTEST_ADDOPTS", None)
    plugins = "bw613_probe,bw613_intervene" if args.probe else "bw613_probe"
    env.update(
        {
            "UV_PROJECT_ENVIRONMENT": env.get("UV_PROJECT_ENVIRONMENT", "venv"),
            "PYTHONPATH": os.pathsep.join(p for p in (str(HERE), env.get("PYTHONPATH")) if p),
            "PYTEST_PLUGINS": plugins,
            "BW613_OUT": str(trial_dir),
            "BW613_TRIAL": trial,
            "BW613_TRACE_DIR": str(trial_dir / "trace"),
        }
    )
    if args.probe:
        env["BW613_PROBE"] = args.probe
    if whole_selection:
        command = ["uv", "run", "python", str(GATE), "--full", "--only", "pytest"]
    else:
        command = ["uv", "run", "python", str(GATE), "--fast", "--only", "pytest", ROWS[row]]
    if args.nice:
        command = ["nice", "-n", str(args.nice), *command]
    load_before = _loadavg()
    usage_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started_wall = time.time_ns()
    started = time.monotonic()
    timed_out = False
    with (trial_dir / "gates.log").open("w") as log:
        proc = subprocess.Popen(
            command,
            cwd=str(REPO),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            text=True,
        )
        try:
            exit_code = proc.wait(timeout=args.timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            exit_code = -signal.SIGKILL
        except BaseException:
            # An interrupted runner must not leave its session behind:
            # xdist workers, a test daemon, the gate wrapper itself.
            _kill_session(proc.pid)
            proc.wait(timeout=30)
            raise
    leftover = _kill_session(proc.pid)
    if timed_out:
        proc.wait(timeout=30)
    elapsed = time.monotonic() - started
    usage_after = resource.getrusage(resource.RUSAGE_CHILDREN)
    load_after = _loadavg()

    junit: dict[str, Any] | None = None
    junit_path = _newest_gate_artifact("pytest-junit.xml", started_wall / 1e9)
    if junit_path is not None:
        shutil.copyfile(junit_path, trial_dir / "junit.xml")
        pytest_log = junit_path.with_name("pytest.log")
        if pytest_log.is_file():
            # The complete pytest output: failure sections with their
            # captured stderr and log, which the junitxml does not carry.
            # Sanitized on the way in: pytest prints its temp root, which
            # carries the account name.
            (trial_dir / "pytest.log").write_text(
                _sanitize_text(
                    pytest_log.read_text(encoding="utf-8", errors="replace"), home, repo
                ),
                encoding="utf-8",
            )
        try:
            junit = _junit_counts(trial_dir / "junit.xml")
        except (ET.ParseError, OSError, ValueError) as exc:
            junit = None
            (trial_dir / "junit-error.txt").write_text(str(exc), encoding="utf-8")
    workers = sorted(path.name for path in (trial_dir / "_plugin").glob("_worker-*"))
    return {
        "command": command,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "leftover": leftover,
        "elapsed": round(elapsed, 3),
        "junit": junit,
        "load_before": load_before,
        "load_after": load_after,
        "usage_delta": (
            round(usage_after.ru_utime - usage_before.ru_utime, 3),
            round(usage_after.ru_stime - usage_before.ru_stime, 3),
        ),
        "started_wall_ns": started_wall,
        "gate_lines": [
            ln for ln in _read(trial_dir / "gates.log").splitlines() if ln.startswith("GATE ")
        ],
        "workers": [name.removeprefix("_worker-") for name in workers],
        "home": home,
        "repo": repo,
    }


def _selection_totals(junit_all: dict[str, Any] | None, exit_code: int) -> dict[str, Any]:
    totals: dict[str, Any] = {k: v for k, v in (junit_all or {}).items() if k != "cases"}
    totals["gate_exit_code"] = exit_code
    totals["failed_tests"] = sorted(
        f"{case.get('classname')}::{case.get('name')}"
        for case in (junit_all or {}).get("cases", [])
        if "failure" in case or "error" in case
    )
    return totals


def _row_artifacts(trial_dir: Path, row: int, junit_all: dict[str, Any] | None) -> tuple[Any, Any]:
    """In the gates selection every row shares one run: pick this row's
    probe record and its testcase out of the whole selection's artifacts."""
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", ROWS[row])[-96:]
    files = sorted((trial_dir / "_plugin").glob(f"*__{stem}.*.json"))
    plugin = _read_json(files[0]) if files else None
    junit: dict[str, Any] | None = None
    if junit_all is not None:
        path, _, name = ROWS[row].partition("::")
        cases = [
            case
            for case in junit_all["cases"]
            if case["name"] == name
            and case["classname"] == path.removesuffix(".py").replace("/", ".")
        ]
        junit = dict(junit_all)
        junit["cases"] = cases
        junit["tests"] = len(cases)
        junit["failures"] = sum(1 for case in cases if "failure" in case)
        junit["errors"] = sum(1 for case in cases if "error" in case)
        junit["skipped"] = sum(1 for case in cases if "skipped" in case)
    return junit, plugin


def execute(
    args: argparse.Namespace,
    env_block: dict[str, Any],
    row: int,
    condition: str,
    index: int,
    generators: Generators,
) -> dict[str, Any]:
    """One row's record. In the ``gates`` selection the four rows share one
    run: the first row runs it, the others read the same artifacts."""
    whole_selection = args.selection == "gates"
    unit = "all" if whole_selection else f"r{row}"
    trial = f"{args.prefix}-{condition[0]}-{unit}-{index:04d}"
    trial_dir = Path(args.out) / "trials" / trial
    facts = _RUN_CACHE.get(trial)
    if facts is None:
        trial_dir.mkdir(parents=True, exist_ok=True)
        (trial_dir / "trace").mkdir(exist_ok=True)
        facts = _run_gates(args, trial, trial_dir, whole_selection, row)
        if whole_selection:
            _RUN_CACHE[trial] = facts
    exit_code, timed_out, leftover = facts["exit_code"], facts["timed_out"], facts["leftover"]
    elapsed, junit_all = facts["elapsed"], facts["junit"]
    load_before, load_after = facts["load_before"], facts["load_after"]
    started_wall = facts["started_wall_ns"]
    home, repo = facts["home"], facts["repo"]

    if whole_selection:
        junit, plugin = _row_artifacts(trial_dir, row, junit_all)
    else:
        junit = junit_all
        files = sorted((trial_dir / "_plugin").glob("*.teardown.json"))
        files += sorted((trial_dir / "_plugin").glob("*.setup-failed.json"))
        plugin = _read_json(files[0]) if files else None
        if junit is None or junit["tests"] != 1:
            # no row ran: whatever the plugin wrote belongs to no record
            plugin = None
    # In the gates selection a red elsewhere in the suite is not this row's
    # result: once the row's own testcase is in the junitxml, its verdict
    # comes from that testcase and its probe record, and the whole
    # selection's exit code is reported beside it.
    row_ran = whole_selection and junit is not None and junit["tests"] == 1
    outcome, reason = classify(0 if row_ran else exit_code, junit, plugin)
    if timed_out:
        outcome, reason = "infrastructure_error", f"runner timeout after {args.timeout_s}s"

    gate_lines = facts["gate_lines"]
    case_time = junit["cases"][0]["time_s"] if junit and junit["cases"] else None
    record: dict[str, Any] = {
        "schema": "bw613-record/1",
        "trial_id": trial,
        "row": row,
        "test_id": ROWS[row],
        "venue": env_block["venue"],
        "image": env_block["image"],
        "os": env_block["os"],
        "hardware": env_block["hardware"],
        "git_sha": env_block["git"]["sha"],
        "sdk_pin": env_block["sdk_pin"],
        "python": env_block["python"],
        "uv": env_block["uv"],
        "lockfile": env_block["lockfile"],
        "harness_sha256": env_block["harness"],
        "gates_command": facts["command"],
        "selection": (
            "CI's gates test step with the probe loaded: gate.py --full, the whole "
            "gates selection under pytest-xdist -n auto, -m 'not timing and not browser'"
            if whole_selection
            else "PYTEST_PLUGINS=bw613_probe uv run pytest --junitxml=<gate log> "
            + ROWS[row]
            + " -m 'not browser'"
        ),
        # The whole selection's own result sits beside the row's verdict, so
        # a red elsewhere in the suite is never read as this row's result:
        # totals, the gate's exit code, and every test that failed.
        "selection_totals": _selection_totals(junit_all, exit_code) if whole_selection else None,
        "worker_count": len(facts["workers"]) if whole_selection else 1,
        "workers": facts["workers"] if whole_selection else ["main"],
        "interventions": _parse_probe(args.probe) if args.probe else None,
        "load_profile": {
            "condition": condition,
            "generators": generators.count if condition == "loaded" else 0,
            "generator": "bw613_loadgen.py (one single-threaded busy loop per process)"
            if condition == "loaded"
            else None,
            "generator_ceiling": {
                "count_basis": "one per effective CPU, requested"
                if condition == "loaded"
                else "not applicable",
                "requested": generators.requested if condition == "loaded" else 0,
                "count_cap": GENERATOR_COUNT_CEILING,
                "max_seconds_each": generators.max_seconds if condition == "loaded" else None,
                "duty_cycle": "100 percent while running" if condition == "loaded" else None,
                "stop": "stop file, then 10 s wait, then kill",
            },
            "nice": args.nice,
            "host_loadavg_before": load_before,
            "host_loadavg_after": load_after,
        },
        "started_wall": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started_wall / 1e9)),
        "started_wall_ns": started_wall,
        "elapsed": {
            "gates_wall_s": elapsed,
            "pytest_suite_time_s": junit["suite_time_s"] if junit else None,
            "test_case_time_s": case_time,
            "child_user_cpu_s": facts["usage_delta"][0],
            "child_sys_cpu_s": facts["usage_delta"][1],
        },
        "outcome": outcome,
        "failure_signature": _sanitize_text(reason, home, repo),
        "failure_signature_class": _norm_signature(reason),
        "gates": {
            "exit_code": exit_code,
            "lines": gate_lines,
            "runner_timeout": timed_out,
            "leftover_processes_killed": leftover,
        },
        "junit": {k: v for k, v in (junit or {}).items() if k != "cases"},
    }
    if plugin is not None:
        record["boundaries"] = plugin.get("boundaries", {})
        record["logs"] = plugin.get("logs", [])
        record["warnings"] = plugin.get("warnings", [])
        record["phases"] = plugin.get("phases", {})
        record["failures"] = plugin.get("failures", {})
        record["post_hoc"] = plugin.get("post_hoc", {})
        if "daemon_stderr_tail" in plugin:
            record["daemon_stderr_tail"] = plugin["daemon_stderr_tail"]
        if "events" in plugin:
            record["pytest_process_events"] = plugin["events"]
    record["child_traces"] = _child_traces(trial_dir)
    return _sanitize(record, home, repo)


def _mark_unloaded(record: dict[str, Any], gen: Generators) -> None:
    """The generator ceiling is a backstop. An execution that ran while a
    generator was reaching it, or after, did not carry the full load, so it
    is not a loaded result: it becomes an infrastructure error and keeps its
    first verdict beside it."""
    profile = record["load_profile"]
    if "ceiling" not in profile.get("generator_stopped_by", []):
        return
    unloaded_at = gen.started_wall_ns + int(gen.max_seconds * 1e9)
    ended_ns = record["started_wall_ns"] + int(record["elapsed"]["gates_wall_s"] * 1e9)
    if ended_ns <= unloaded_at:
        return
    reason = (
        f"a load generator reached its {gen.max_seconds:.0f} s ceiling during this execution; "
        "the execution did not carry the full load"
    )
    record["verdict_before_ceiling_check"] = record["outcome"]
    record["outcome"] = "infrastructure_error"
    record["failure_signature"] = reason
    record["failure_signature_class"] = reason


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    def stats(values: list[float]) -> dict[str, Any]:
        if not values:
            return {}
        ordered = sorted(values)
        return {
            "n": len(ordered),
            "median": round(statistics.median(ordered), 3),
            "p95": round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 3),
            "max": round(ordered[-1], 3),
        }

    out: dict[str, Any] = {}
    for row in ROWS:
        for condition in CONDITIONS:
            subset = [
                r
                for r in records
                if r["row"] == row and r["load_profile"]["condition"] == condition
            ]
            counts = {
                "passed": 0,
                "failed": 0,
                "phase_error": 0,
                "infrastructure_error": 0,
                "skipped": 0,
            }
            for r in subset:
                counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
            out[f"row{row}-{condition}"] = {
                "test_id": ROWS[row],
                "attempted": len(subset),
                "verdicts": counts,
                "gates_wall_s": stats([r["elapsed"]["gates_wall_s"] for r in subset]),
                "test_case_time_s": stats(
                    [
                        r["elapsed"]["test_case_time_s"]
                        for r in subset
                        if r["elapsed"]["test_case_time_s"] is not None
                    ]
                ),
                "failure_signature_classes": sorted(
                    {r["failure_signature_class"] for r in subset if r["outcome"] != "passed"}
                ),
            }
    return out


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--venue", required=True)
    parser.add_argument("--image", default=None)
    parser.add_argument("--out", required=True)
    parser.add_argument("--rows", default="1,2,3,4")
    parser.add_argument("--conditions", default=",".join(CONDITIONS))
    parser.add_argument("--n", type=int, default=30)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--generators", type=int, default=None)
    parser.add_argument(
        "--generator-max-seconds",
        type=float,
        default=None,
        help=(
            "wall-clock ceiling for each load generator (they also stop at the stop file); "
            "default 180 s in the isolated selection, 1800 s in the gates selection"
        ),
    )
    parser.add_argument("--nice", type=int, default=0)
    parser.add_argument("--timeout-s", type=int, default=None)
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--prefix", default=None)
    parser.add_argument(
        "--selection",
        choices=("isolated", "gates"),
        default="isolated",
        help=(
            "isolated: each row alone, one worker (the ADR's baseline venue). "
            "gates: CI's own gates test step, the whole selection under xdist "
            "-n auto (the ADR's fallback venue when isolation does not reproduce)"
        ),
    )
    parser.add_argument(
        "--probe",
        default=None,
        help="causal-probe interventions, k=v,k=v (loads bw613_intervene; never for measurement)",
    )
    args = parser.parse_args(argv)
    if args.timeout_s is None:
        args.timeout_s = 600 if args.selection == "isolated" else 3600
    if args.generator_max_seconds is None:
        args.generator_max_seconds = (
            GENERATOR_MAX_SECONDS if args.selection == "isolated" else GATES_GENERATOR_MAX_SECONDS
        )
    rows = [int(r) for r in args.rows.split(",")]
    conditions = [c for c in args.conditions.split(",") if c in CONDITIONS]
    if not rows or not conditions or any(r not in ROWS for r in rows):
        parser.error("rows and conditions must name the ledger rows")
    args.prefix = args.prefix or re.sub(r"[^a-z0-9]+", "", args.venue.lower())[:12]

    env_block = environment(args.venue, args.image, args.base)
    if args.generators is None:
        args.generators = env_block["hardware"]["effective_cpu_capacity"]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "environment.json").write_text(
        json.dumps(env_block, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "venue": env_block["venue"],
                "os": env_block["os"]["platform"],
                "cpus": env_block["hardware"]["effective_cpu_capacity"],
                "git": env_block["git"]["sha"][:12],
                "generators": args.generators,
                "nice": args.nice,
            }
        ),
        flush=True,
    )

    records: list[dict[str, Any]] = []
    path = out / "records.jsonl"
    if path.exists() and args.start == 1:
        path.unlink()
    with path.open("a", encoding="utf-8") as sink:
        for index in range(args.start, args.start + args.n):
            for condition in conditions:
                load_dir = out / "trials" / f"load-{condition[0]}-{index:04d}"
                load_dir.mkdir(parents=True, exist_ok=True)
                with Generators(
                    args.generators if condition == "loaded" else 0,
                    args.nice,
                    load_dir,
                    args.generator_max_seconds,
                ) as gen:
                    block = [execute(args, env_block, row, condition, index, gen) for row in rows]
                    # Generators print their line on exit, so they must have
                    # stopped before their rates can be read.
                    gen.stop()
                    rates = gen.rates()
                    if condition == "loaded":
                        for record in block:
                            record["load_profile"]["generator_iterations"] = sum(
                                int(r.get("iterations", 0)) for r in rates
                            )
                            record["load_profile"]["generator_rate_per_s"] = [
                                r.get("rate_per_s") for r in rates
                            ]
                            # "stop-file" is the normal ending; "ceiling"
                            # means a generator ran out its own clock.
                            record["load_profile"]["generator_stopped_by"] = sorted(
                                {str(r.get("stopped_by", "unparseable")) for r in rates}
                            )
                            _mark_unloaded(record, gen)
                    (load_dir / "generators.json").write_text(
                        json.dumps(
                            {
                                "count": gen.count,
                                "requested": gen.requested,
                                "nice": args.nice,
                                "max_seconds_each": gen.max_seconds,
                                "rows": rates,
                            },
                            sort_keys=True,
                        ),
                        encoding="utf-8",
                    )
                    for record in block:
                        sink.write(json.dumps(record, sort_keys=True) + "\n")
                        sink.flush()
                        records.append(record)
                        print(
                            f"{record['trial_id']} {record['outcome']:21s} "
                            f"wall={record['elapsed']['gates_wall_s']:7.2f}s "
                            f"test={record['elapsed']['test_case_time_s']} "
                            f"{record['failure_signature'][:90]}",
                            flush=True,
                        )
    summary = summarize(records)
    (out / f"summary-{args.start:04d}.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8"
    )
    for key, entry in summary.items():
        verdicts = entry["verdicts"]
        wall = entry["gates_wall_s"]
        print(
            f"{key:16s} attempted={entry['attempted']:3d} passed={verdicts['passed']:3d} "
            f"failed={verdicts['failed']:3d} phase_error={verdicts['phase_error']:3d} "
            f"infra={verdicts['infrastructure_error']:3d} skipped={verdicts['skipped']:3d} "
            f"wall median={wall.get('median')} p95={wall.get('p95')} max={wall.get('max')}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
