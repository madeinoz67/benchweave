#!/bin/sh
# Create one isolated gateway verification run.
#
# usage: new-run.sh <slug>
#
# Makes two directories:
#   evidence: <repo>/.verify/<run-id>/   (gitignored; the proof lives here)
#   scratch:  <scratch-root>/<run-id>/   (outside the checkout; the gateway's
#             data directory and its supervision files live under it)
#
# Prints `run_dir=`, `data_dir=` and `run_id=` (sourceable), and writes the
# same values to <run-dir>/run.env plus the ownership marker run.json. Both
# directories are mode 0700 from creation and each is created EXCLUSIVELY:
# two runs that ask for the same slug in the same second never share one
# directory (the second takes a numbered suffix; the leaf mkdir is
# exclusive by construction).
#
# magpie-ctf #85 lessons held here: the slug is validated, the scratch root
# is canonicalised BEFORE the inside-checkout comparison (a relative or
# symlinked root cannot slip inside the checkout), and every directory this
# script creates is recorded in run.json so cleanup can prove ownership.
set -eu
umask 077

slug=${1:-}
case $slug in
    ''|*[!a-z0-9-]*)
        echo "new-run: slug must be lowercase letters, digits and hyphens (got: $slug)" >&2
        exit 64
        ;;
esac
case $slug in
    -*) echo "new-run: slug must not start with a hyphen" >&2; exit 64 ;;
esac
[ "${#slug}" -le 40 ] || { echo "new-run: slug longer than 40 characters" >&2; exit 64; }

here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(git -C "$here" rev-parse --show-toplevel) || {
    echo "new-run: cannot find the repository root from $here" >&2
    exit 64
}
repo=$(cd "$repo" && pwd -P)
revision=$(git -C "$repo" rev-parse HEAD)

scratch_base=${BW_VERIFY_SCRATCH_ROOT:-${TMPDIR:-/tmp}/bw-gw-verify}
mkdir -p "$scratch_base"
scratch_base=$(cd "$scratch_base" && pwd -P)

case $scratch_base in
    "$repo"|"$repo"/*)
        echo "new-run: scratch root $scratch_base is inside the checkout $repo;" >&2
        echo "new-run: set BW_VERIFY_SCRATCH_ROOT to a directory outside it." >&2
        exit 64
        ;;
esac

stamp=$(date -u +%Y%m%dT%H%M%SZ)

# The parents are shared, not exclusive; only the run-directory leaf is.
mkdir -p "$repo/.verify"

# Exclusive creation of the run pair: the leaf mkdir runs without -p and is
# the exclusivity guarantee; a same-second collision takes a numbered suffix.
run_id=$stamp-$slug
suffix=0
until ev_dir=$repo/.verify/$run_id \
      && sc_dir=$scratch_base/$run_id \
      && { mkdir "$ev_dir" 2>/dev/null || false; } \
      && { mkdir "$sc_dir" 2>/dev/null || { rmdir "$ev_dir" 2>/dev/null || true; false; }; }
do
    suffix=$((suffix + 1))
    if [ "$suffix" -gt 9 ]; then
        echo "new-run: ten collisions on $stamp-$slug; refusing" >&2
        exit 1
    fi
    run_id=$stamp-$slug-$suffix
done

mkdir "$sc_dir/data"
data_dir=$sc_dir/data

now=$(date -u +%Y-%m-%dT%H:%M:%SZ)

# The ownership marker: everything cleanup is later allowed to touch is
# named here, and nothing else. Mode 0600 (umask above); it holds paths and
# ids, never a credential.
cat >"$ev_dir/run.json" <<EOF
{
  "schema": 1,
  "kind": "benchweave-verify-run",
  "run_id": "$run_id",
  "created_utc": "$now",
  "repo": "$repo",
  "revision": "$revision",
  "evidence_dir": "$ev_dir",
  "scratch_run_dir": "$sc_dir",
  "data_dir": "$data_dir"
}
EOF

printf 'RUN_DIR=%s\nDATA_DIR=%s\nRUN_ID=%s\n' "$ev_dir" "$data_dir" "$run_id" \
    >"$ev_dir/run.env"
mkdir "$ev_dir/logs"

printf 'run_dir=%s\ndata_dir=%s\nrun_id=%s\n' "$ev_dir" "$data_dir" "$run_id"
