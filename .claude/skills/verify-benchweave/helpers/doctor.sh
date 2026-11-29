#!/bin/sh
# Read-only health check for one launched verification run.
#
# usage: doctor.sh <run-dir>
#
# Answers "is this instance the one the manifest recorded, and is it safe
# to drive?" Exits 0 ONLY when every check below positively matches; any
# mismatch, missing record or unknown answer fails (exit 1) — an
# unverifiable instance is never scored as healthy (magpie-ctf #85: no
# control may score an unknown as a pass).
#
#   1. manifest  — manifest.json parses, carries the run's own run_id, and
#                  its data_dir is the one run.json recorded;
#   2. ownership — `status --data-dir --json` reports verdict `ours` with
#                  the manifest's pid AND gateway_id (the product's own
#                  process-identity verdict, not a bare kill -0);
#   3. liveness  — the recorded pid answers kill -0;
#   4. REST view — an authenticated `status --gateway <manifest url> --json`
#                  returns the bench inventory AND the SAME gateway_id the
#                  manifest recorded (a port squatter fails here).
#
# It mints no browser session (ui-login is never invoked) and mutates no
# gateway state: every command it runs is a read.
set -eu
umask 077

UV_PROJECT_ENVIRONMENT=${BW_VERIFY_VENV:-venv}
export UV_PROJECT_ENVIRONMENT

run_dir=${1:?usage: doctor.sh <run-dir>}
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(git -C "$here" rev-parse --show-toplevel) || exit 64
repo=$(cd "$repo" && pwd -P)
run_dir=$(cd "$run_dir" && pwd -P)
case $run_dir in
    "$repo"/.verify/*) ;;
    *) echo "doctor: $run_dir is not under $repo/.verify/ — refusing" >&2; exit 64 ;;
esac
[ -f "$run_dir/run.json" ] || { echo "doctor: no run.json marker in $run_dir" >&2; exit 64; }

fail() {
    echo "doctor: FAIL $1" >&2
    exit 1
}

# --- 1. the manifest -------------------------------------------------------------
manifest=$run_dir/manifest.json
[ -f "$manifest" ] || fail "manifest absent: $manifest (has launch.sh run?)"
python3 - "$manifest" "$run_dir/run.json" <<'PY' || fail "manifest does not match its run record"
import json, sys
with open(sys.argv[1]) as fh:
    m = json.load(fh)
with open(sys.argv[2]) as fh:
    r = json.load(fh)
assert m.get("schema") == 1, "manifest schema"
assert m.get("kind") == "benchweave-verify-run", "manifest kind"
assert m.get("run_id") == r.get("run_id"), "manifest run_id differs from run.json"
assert m.get("data_dir") == r.get("data_dir"), "manifest data_dir differs from run.json"
for key in ("pid", "gateway_id", "base_url", "port", "host"):
    assert m.get(key), f"manifest missing {key}"
chain = m.get("identity_chain")
if chain:
    last = chain[-1]
    assert m["pid"] == last["pid"], (
        f"manifest pid {m['pid']} is not the identity chain's latest ({last['pid']})"
    )
    assert m["gateway_id"] == last["gateway_id"], "chain tail gateway id differs"
PY
m_pid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["pid"])' "$manifest")
m_gid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["gateway_id"])' "$manifest")
m_url=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["base_url"])' "$manifest")
m_dir=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["data_dir"])' "$manifest")

# --- 2-3. ownership + liveness through the product's own verdict ------------------
here2=$run_dir/.doctor
mkdir -p "$here2"
( cd "$repo" && uv run --no-sync benchweave status --data-dir "$m_dir" --json ) \
    >"$here2/lifecycle.json" 2>"$here2/lifecycle.err" \
    || fail "lifecycle status exited non-zero (see $here2/lifecycle.err)"
python3 - "$here2/lifecycle.json" "$m_pid" "$m_gid" <<'PY' || fail "process identity does not match the manifest"
import json, sys
with open(sys.argv[1]) as fh:
    pid = json.load(fh)["pid"]
assert pid.get("verdict") == "ours", f"verdict is {pid.get('verdict')!r}, not 'ours'"
assert pid.get("pid") == int(sys.argv[2]), f"pidfile names {pid.get('pid')}, manifest records {sys.argv[2]}"
assert pid.get("gateway_id") == sys.argv[3], f"gateway id {pid.get('gateway_id')!r} != manifest {sys.argv[3]!r}"
PY
if kill -0 "$m_pid" 2>/dev/null; then
    : # alive
else
    fail "pid $m_pid does not answer kill -0 (dead or recycled)"
fi

# --- 4. the authenticated REST view, same gateway ---------------------------------
token=$( cd "$repo" && uv run --no-sync benchweave token --data-dir "$m_dir" ) \
    || fail "operator token mint failed (is $m_dir still a data directory?)"
export BW_VERIFY_REDACT="$token"
( cd "$repo" && BENCHWEAVE_TOKEN=$token uv run --no-sync benchweave status \
    --gateway "$m_url" --json ) >"$here2/rest.json" 2>"$here2/rest.err" \
    || fail "authenticated status --gateway failed (see $here2/rest.err)"
python3 - "$here2/rest.json" "$m_gid" <<'PY' || fail "REST view is not the manifest's gateway"
import json, sys
with open(sys.argv[1]) as fh:
    payload = json.load(fh)
assert "benches" in payload and "gateway" in payload, "no bench inventory in the payload"
gid = payload["gateway"].get("gateway_id")
assert gid == sys.argv[2], f"REST gateway_id {gid!r} != manifest {sys.argv[2]!r}"
PY

echo "doctor: ok — manifest matches, pid $m_pid is ours (gateway $m_gid), authenticated inventory at $m_url"
