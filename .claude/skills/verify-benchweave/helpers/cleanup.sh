#!/bin/sh
# Tear down one verification run's gateway and scratch state; keep the evidence.
#
# usage: cleanup.sh <run-dir>
#
# magpie-ctf #85 lesson set, enforced here:
#   - the run MANIFEST is required; a supplied path is not proof of ownership.
#     A run dir without run.json + manifest.json is refused, deleting nothing.
#   - the scratch paths removed are exactly the ones run.json recorded,
#     canonicalised before comparison, and never anything inside the checkout.
#   - the daemon is stopped only through the product's own stop verb; a stop
#     ERROR aborts with nothing deleted, and so does any state that still
#     reports the gateway running afterwards.
#   - the owned pid must be gone and the owned listener closed before any
#     removal happens (lsof missing = cannot verify = fail closed).
#   - the evidence directory is never deleted; cleanup ends by proving it
#     is still there and non-empty.
set -eu
umask 077

UV_PROJECT_ENVIRONMENT=${BW_VERIFY_VENV:-venv}
export UV_PROJECT_ENVIRONMENT

run_dir_arg=${1:?usage: cleanup.sh <run-dir>}
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(git -C "$here" rev-parse --show-toplevel) || exit 64
repo=$(cd "$repo" && pwd -P)
run_dir=$(cd "$run_dir_arg" && pwd -P) || {
    echo "cleanup: $run_dir_arg is not a directory" >&2
    exit 64
}
case $run_dir in
    "$repo"/.verify/*) ;;
    *) echo "cleanup: $run_dir is not under $repo/.verify/ — not a verification run; refusing" >&2
       exit 64 ;;
esac

refuse() {
    echo "cleanup: REFUSED — $1" >&2
    echo "cleanup: nothing was deleted; the evidence stays in $run_dir" >&2
    exit 1
}

[ -f "$run_dir/run.json" ] || refuse "no run.json marker in $run_dir"
[ -f "$run_dir/manifest.json" ] || refuse "no manifest.json in $run_dir (was launch.sh run?)"

# --- the manifest must agree with the run record ----------------------------------
if ! python3 - "$run_dir/manifest.json" "$run_dir/run.json" \
        2>"$run_dir/logs/refusal-detail.txt" <<'PY'
import json, sys
with open(sys.argv[1]) as fh:
    m = json.load(fh)
with open(sys.argv[2]) as fh:
    r = json.load(fh)
assert m.get("schema") == 1 and m.get("kind") == "benchweave-verify-run"
assert m.get("run_id") == r.get("run_id"), "run_id differs"
assert m.get("data_dir") == r.get("data_dir"), "data_dir differs"
for key in ("pid", "gateway_id", "host", "port", "base_url"):
    assert m.get(key), f"manifest missing {key}"
assert r.get("scratch_run_dir"), "run.json missing scratch_run_dir"
chain = m.get("identity_chain")
if chain:
    # the identity the checks below compare MUST be the chain's latest
    # entry — a stale top-level pid (or a tampered chain tail) refuses here
    last = chain[-1]
    assert m["pid"] == last["pid"], (
        f"manifest pid {m['pid']} is not the identity chain's latest "
        f"({last['pid']}); a restart did not finish recording"
    )
    assert m["gateway_id"] == last["gateway_id"], "chain tail gateway id differs"
PY
then
    refuse "manifest disagrees with its run record: $(tail -1 "$run_dir/logs/refusal-detail.txt")"
fi
m_pid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["pid"])' "$run_dir/manifest.json")
m_gid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["gateway_id"])' "$run_dir/manifest.json")
m_port=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["port"])' "$run_dir/manifest.json")
m_dir=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["data_dir"])' "$run_dir/manifest.json")
s_dir=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["scratch_run_dir"])' "$run_dir/run.json")

# --- the scratch this run may remove: canonical, outside the checkout -------------
scratch=$(cd "$s_dir" 2>/dev/null && pwd -P) || refuse "recorded scratch $s_dir does not exist"
case $scratch in
    "$repo"|"$repo"/*) refuse "recorded scratch $scratch resolves inside the checkout" ;;
esac
data_canon=$(cd "$m_dir" 2>/dev/null && pwd -P) || refuse "recorded data dir $m_dir does not exist"
case $data_canon in
    "$scratch"/*) ;;
    *) refuse "data dir $data_canon is not under this run's scratch $scratch" ;;
esac

step=$here/step.sh
cd "$repo"

# --- if a pidfile exists it must still name THIS run's gateway --------------------
if [ -f "${data_canon}.pid" ]; then
    if ! python3 - "${data_canon}.pid" "$m_pid" "$m_gid" \
            2>"$run_dir/logs/refusal-detail.txt" <<'PY'
import json, sys
with open(sys.argv[1]) as fh:
    p = json.load(fh)
assert p.get("pid") == int(sys.argv[2]), f"pidfile names pid {p.get('pid')}, manifest records {sys.argv[2]}"
assert p.get("gateway_id") == sys.argv[3], f"pidfile gateway {p.get('gateway_id')!r} != manifest {sys.argv[3]!r}"
PY
    then
        refuse "the pidfile names a gateway this run does not own: $(tail -1 "$run_dir/logs/refusal-detail.txt")"
    fi
fi

# --- stop, through the product's own verb (recorded) ------------------------------
rm -f "$run_dir/logs/refusal-detail.txt" # the checks above create it empty on success
if ! "$step" "$run_dir" stop -- uv run --no-sync benchweave stop --data-dir "$data_canon"; then
    refuse "stop exited non-zero (a live run refuses plain stop; nothing was deleted)"
fi

# --- prove it stopped: verdict not-ours AND the pid gone --------------------------
( uv run --no-sync benchweave status --data-dir "$data_canon" --json ) \
    >"$run_dir/logs/post-stop-lifecycle.json" 2>"$run_dir/logs/post-stop-lifecycle.err"
verdict=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["pid"]["verdict"])' \
    "$run_dir/logs/post-stop-lifecycle.json") || verdict=unreadable
[ "$verdict" != ours ] || refuse "lifecycle still reports verdict 'ours' after stop"
if kill -0 "$m_pid" 2>/dev/null; then
    refuse "pid $m_pid still answers kill -0 after stop"
fi

# --- prove the listener closed ------------------------------------------------------
command -v lsof >/dev/null 2>&1 || refuse "lsof is absent: the listener cannot be verified, so this is not a pass"
lsof -nP -iTCP:"$m_port" -sTCP:LISTEN >"$run_dir/logs/post-stop-listeners.txt" 2>/dev/null || true
if awk -v pid="$m_pid" '$2 == pid { found = 1 } END { exit found ? 0 : 1 }' \
    "$run_dir/logs/post-stop-listeners.txt"; then
    refuse "pid $m_pid still listens on port $m_port"
fi

# --- only now: remove exactly the recorded scratch ----------------------------------
rm -rf -- "$scratch"

# --- and prove the evidence survived -------------------------------------------------
n_logs=$(find "$run_dir/logs" -type f 2>/dev/null | wc -l | tr -d ' ')
[ "$n_logs" -gt 0 ] || refuse "no evidence files found after cleanup — investigate before touching anything"
{
    echo "cleanup utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "run_id: $(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["run_id"])' "$run_dir/manifest.json")"
    echo "stopped pid: $m_pid (gone; kill -0 fails)"
    echo "listener on port $m_port: no row owned by pid $m_pid (raw: logs/post-stop-listeners.txt)"
    echo "removed scratch: $scratch"
    echo "evidence kept: $run_dir ($n_logs files under logs/)"
} >"$run_dir/logs/cleanup.txt"

echo "cleanup: stopped pid $m_pid, removed $scratch"
echo "cleanup: evidence kept — $run_dir ($n_logs files under logs/)"
