#!/bin/sh
# Restart the run's gateway IN PLACE (same host, same port), then record the
# new process identity in the run manifest's identity chain.
#
# usage: restart.sh <run-dir>
#
# Why this exists (the wave-1 HIGH): a restart replaces the process pid
# while the manifest kept the launch pid, so cleanup's ownership check
# refused forever and the run could not be torn down by the skill. The Ops
# ruling is restart-updates-manifest: THIS step is the only supported way
# to restart inside a verification run.
#
# What it guarantees:
#   - the restart carries the run's OWN host and port (the map's old
#     no-flag form restarted onto the default port 8125 — on a machine
#     where another service holds it the new daemon dies right after
#     start-reported readiness, and the run's base_url is dead either way);
#   - the new identity is recorded ONLY after `status --data-dir --json`
#     proves verdict `ours` with the run's gateway_id and a NEW pid;
#   - the manifest keeps its top-level pid/gateway_id equal to the LATEST
#     chain entry (doctor and cleanup compare the latest), and the whole
#     chain is appended, never rewritten — a stale or tampered chain still
#     refuses cleanup (the top-level fields and the chain's last entry
#     must agree).
#
# Read-only with respect to everything except the manifest, run.env and the
# recorded steps. Exits 0 only with the new identity verified and recorded.
set -eu
umask 077

UV_PROJECT_ENVIRONMENT=${BW_VERIFY_VENV:-venv}
export UV_PROJECT_ENVIRONMENT

run_dir=${1:?usage: restart.sh <run-dir>}
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(git -C "$here" rev-parse --show-toplevel) || exit 64
repo=$(cd "$repo" && pwd -P)
run_dir=$(cd "$run_dir" && pwd -P)
case $run_dir in
    "$repo"/.verify/*) ;;
    *) echo "restart: $run_dir is not under $repo/.verify/ — refusing" >&2; exit 64 ;;
esac
[ -f "$run_dir/run.json" ] || { echo "restart: no run.json marker in $run_dir" >&2; exit 64; }
[ -f "$run_dir/manifest.json" ] || { echo "restart: no manifest.json in $run_dir (launch first)" >&2; exit 64; }

m_host=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["host"])' "$run_dir/manifest.json")
m_port=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["port"])' "$run_dir/manifest.json")
m_dir=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["data_dir"])' "$run_dir/manifest.json")
m_pid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["pid"])' "$run_dir/manifest.json")
m_gid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["gateway_id"])' "$run_dir/manifest.json")

step=$here/step.sh
cd "$repo"

# --- the restart itself: same host, same port, recorded ---------------------------
"$step" "$run_dir" restart -- uv run --no-sync benchweave restart \
    --data-dir "$m_dir" --host "$m_host" --port "$m_port"

# --- verify the new identity BEFORE recording anything ----------------------------
( uv run --no-sync benchweave status --data-dir "$m_dir" --json ) \
    >"$run_dir/.restart-lifecycle.json" 2>"$run_dir/.restart-lifecycle.err" \
    || { echo "restart: lifecycle status failed after restart" >&2; exit 1; }
if ! python3 - "$run_dir/.restart-lifecycle.json" "$m_pid" "$m_gid" \
        2>"$run_dir/.restart-verify.err" <<'PY'
import json, sys
with open(sys.argv[1]) as fh:
    pid = json.load(fh)["pid"]
assert pid.get("verdict") == "ours", f"verdict is {pid.get('verdict')!r}, not 'ours'"
assert pid.get("gateway_id") == sys.argv[3], (
    f"gateway id {pid.get('gateway_id')!r} != the run's {sys.argv[3]!r}"
)
new_pid = pid.get("pid")
assert isinstance(new_pid, int) and new_pid > 0, f"no pid in the verdict: {pid!r}"
assert new_pid != int(sys.argv[2]), (
    f"the pidfile still names the pre-restart pid {sys.argv[2]}; "
    "recording it would be a no-op chain entry"
)
PY
then
    echo "restart: the new process identity does not verify; manifest NOT updated" >&2
    tail -1 "$run_dir/.restart-verify.err" >&2
    exit 1
fi
new_pid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["pid"]["pid"])' "$run_dir/.restart-lifecycle.json")

# --- record: append the chain, keep the top-level fields LATEST, ATOMICALLY --------
if ! kill -0 "$new_pid" 2>/dev/null; then
    echo "restart: new pid $new_pid does not answer kill -0; manifest NOT updated" >&2
    exit 1
fi
now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
python3 - "$run_dir/manifest.json" "$new_pid" "$m_gid" "$now" <<'PY'
import json, os, sys
path, new_pid, gid, now = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
with open(path) as fh:
    m = json.load(fh)
chain = m.setdefault("identity_chain", [])
if not chain and m.get("pid"):
    # a pre-chain manifest: the launch identity is the chain's first entry
    chain.append({"pid": m["pid"], "gateway_id": m.get("gateway_id", ""),
                  "since_utc": m.get("ready_utc", "")})
chain.append({"pid": new_pid, "gateway_id": gid, "since_utc": now})
m["pid"] = new_pid
m["gateway_id"] = gid
m["restarted_utc"] = now
# atomic: temp beside the target (same filesystem) + rename, mode pinned
tmp = path + ".tmp"
with open(tmp, "w") as fh:
    json.dump(m, fh, indent=2, sort_keys=True)
    fh.write("\n")
os.chmod(tmp, 0o600)
os.replace(tmp, path)
PY

# run.env feeds later shells; keep its pid current too
sed -i.bak -e "s/^pid=.*/pid=$new_pid/" "$run_dir/run.env" && rm -f "$run_dir/run.env.bak"

printf 'restarted: pid %s -> %s (gateway %s, %s:%s unchanged)\n' \
    "$m_pid" "$new_pid" "$m_gid" "$m_host" "$m_port"
printf 'note: every browser session died with the old process — re-mint and re-login before UI drives.\n'
