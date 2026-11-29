#!/bin/sh
# Launch one verification run's gateway: setup, detached start, CLI readiness.
#
# usage: launch.sh <run-dir>
#
# <run-dir> is what new-run.sh printed as run_dir. This helper refuses to
# re-launch a run that already carries a manifest.json.
#
# What it does, all through the product's own verbs, driven with
# `uv run --no-sync` so the exact revision of the checkout is what runs:
#   1. picks a free loopback port (and proves it free with lsof first);
#   2. `benchweave setup --data-dir <fresh scratch>`       (recorded)
#   3. `benchweave start --data-dir ... --host 127.0.0.1 --port ...` (recorded)
#   4. mints an operator token IN PROCESS (never recorded, never echoed);
#   5. polls authenticated `status --gateway ... --json` until it returns
#      the bench inventory, within a 60 s deadline from the start verb;
#   6. records the successful status and the lifecycle verdict;
#   7. writes manifest.json (mode 0600): pid, gateway id, bind address,
#      paths, revision, elapsed — the ownership record cleanup requires.
#
# The ADR's readiness has a second half this helper cannot do: a signed-in
# browser rendering [data-bw-bench-list] at /ui/. The driver does that
# immediately after this helper exits 0; see SKILL.md Drive.
set -eu
umask 077

UV_PROJECT_ENVIRONMENT=${BW_VERIFY_VENV:-venv}
export UV_PROJECT_ENVIRONMENT

run_dir=${1:?usage: launch.sh <run-dir>}
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(git -C "$here" rev-parse --show-toplevel) || exit 64
repo=$(cd "$repo" && pwd -P)
run_dir=$(cd "$run_dir" && pwd -P)
case $run_dir in
    "$repo"/.verify/*) ;;
    *) echo "launch: $run_dir is not under $repo/.verify/ — refusing" >&2; exit 64 ;;
esac
[ -f "$run_dir/run.json" ] || { echo "launch: no run.json marker in $run_dir" >&2; exit 64; }
[ -f "$run_dir/run.env" ] || { echo "launch: no run.env in $run_dir" >&2; exit 64; }
if [ -f "$run_dir/manifest.json" ]; then
    echo "launch: $run_dir already carries a manifest.json — already launched; refusing" >&2
    exit 64
fi
# shellcheck disable=SC1091
. "$run_dir/run.env"

step=$here/step.sh
cd "$repo"

# --- 1. a free loopback port -----------------------------------------------------
command -v lsof >/dev/null 2>&1 || { echo "launch: lsof is required (port checks fail closed without it)" >&2; exit 64; }
port=$(python3 - <<'PY'
import socket
s = socket.socket()
s.bind(("127.0.0.1", 0))
print(s.getsockname()[1])
s.close()
PY
) || exit 64
if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "launch: port $port was taken between the probe and the start; rerun" >&2
    exit 1
fi
base_url=http://127.0.0.1:$port

# --- 2-3. setup, then the detached start (both recorded) -------------------------
"$step" "$run_dir" setup -- uv run --no-sync benchweave setup \
    --data-dir "$data_dir" --json
t0=$(date +%s)
"$step" "$run_dir" start -- uv run --no-sync benchweave start \
    --data-dir "$data_dir" --host 127.0.0.1 --port "$port"

# --- 4. an operator token, minted and kept in this process only ------------------
token=$(uv run --no-sync benchweave token --data-dir "$data_dir") || {
    echo "launch: token mint failed" >&2
    exit 1
}
case $token in *[!A-Za-z0-9_.-]*|'')
    echo "launch: token mint returned an unexpected shape; refusing to use it" >&2
    exit 1 ;;
esac
export BW_VERIFY_REDACT="$token"

# --- 5. CLI readiness: authenticated status returns the bench inventory -----------
deadline=$((t0 + 60))
last=not-yet-polled
while [ "$(date +%s)" -lt "$deadline" ]; do
    if BENCHWEAVE_TOKEN=$token uv run --no-sync benchweave status \
        --gateway "$base_url" --json >"$run_dir/.ready.json" 2>"$run_dir/.ready.err"
    then
        if python3 - "$run_dir/.ready.json" <<'PY'
import json, sys
with open(sys.argv[1]) as fh:
    payload = json.load(fh)
raise SystemExit(0 if isinstance(payload, dict) and "benches" in payload and "gateway" in payload else 1)
PY
        then
            last=ready
            break
        fi
        last="payload-without-inventory"
    else
        last="status-not-ready"
    fi
    sleep 1
done
if [ "$last" != ready ]; then
    echo "launch: gateway did not reach authenticated CLI readiness within 60 s ($last)" >&2
    echo "launch: log tail follows; the run directory keeps everything for diagnosis" >&2
    tail -5 "${data_dir}.log" 2>/dev/null || true
    exit 1
fi
elapsed=$(( $(date +%s) - t0 ))

# --- 6. the lifecycle verdict: pid + gateway id, the ownership facts --------------
"$step" "$run_dir" lifecycle -- uv run --no-sync benchweave status \
    --data-dir "$data_dir" --json
lifecycle_out=$(find "$run_dir/logs" -name '*-lifecycle.out' | head -1)
[ -n "$lifecycle_out" ] || { echo "launch: lifecycle step output not found" >&2; exit 1; }
pid=$(python3 - "$lifecycle_out" <<'PY'
import json, sys
with open(sys.argv[1]) as fh:
    payload = json.load(fh)
print(payload["pid"]["pid"])
PY
) || exit 1
gateway_id=$(python3 - "$lifecycle_out" <<'PY'
import json, sys
with open(sys.argv[1]) as fh:
    payload = json.load(fh)
print(payload["pid"].get("gateway_id") or "")
PY
) || exit 1
verdict=$(python3 - "$lifecycle_out" <<'PY'
import json, sys
with open(sys.argv[1]) as fh:
    payload = json.load(fh)
print(payload["pid"]["verdict"])
PY
) || exit 1
[ "$verdict" = ours ] || {
    echo "launch: lifecycle verdict is '$verdict', not 'ours' — refusing to bless readiness" >&2
    exit 1
}

# --- 7. the manifest: everything cleanup needs to prove ownership -----------------
now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
revision=$(python3 - "$run_dir/run.json" <<'PY'
import json, sys
with open(sys.argv[1]) as fh:
    print(json.load(fh)["revision"])
PY
) || exit 1
cat >"$run_dir/manifest.json" <<EOF
{
  "schema": 1,
  "kind": "benchweave-verify-run",
  "run_id": "$run_id",
  "revision": "$revision",
  "data_dir": "$data_dir",
  "pid": $pid,
  "gateway_id": "$gateway_id",
  "identity_chain": [
    {"pid": $pid, "gateway_id": "$gateway_id", "since_utc": "$now"}
  ],
  "host": "127.0.0.1",
  "port": $port,
  "base_url": "$base_url",
  "pidfile": "${data_dir}.pid",
  "log": "${data_dir}.log",
  "ready_utc": "$now",
  "cli_ready_elapsed_s": $elapsed
}
EOF
chmod 0600 "$run_dir/manifest.json"

# Later shells (each drive step may run in a fresh shell) source run.env;
# give it the live identity too, not just the scaffold's.
printf 'base_url=%s\npid=%s\ngateway_id=%s\n' "$base_url" "$pid" "$gateway_id" \
    >>"$run_dir/run.env"

printf 'manifest=%s\nbase_url=%s\npid=%s\ngateway_id=%s\ncli_ready_elapsed_s=%s\n' \
    "$run_dir/manifest.json" "$base_url" "$pid" "$gateway_id" "$elapsed"
printf 'NOTE: browser readiness ([data-bw-bench-list] at %s/ui/) is the next step for the driver, per SKILL.md.\n' "$base_url"
