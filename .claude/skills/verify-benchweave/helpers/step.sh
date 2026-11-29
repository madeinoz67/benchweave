#!/bin/sh
# Record one verification step: its exact command, its combined output and
# its exit code.
#
# usage: step.sh <run-dir> <label> [--env K=V]... -- <command...>
#
# Writes <run-dir>/logs/NN-<label>.cmd (one argv element per line, so word
# boundaries survive — plus the NAMES of any --env keys, never their
# values), .out (stdout and stderr in terminal order) and .code (the exit
# code), echoes the output and exits with the command's own code, so a
# `set -e` driver stops the way the command itself would.
#
# Credentials: pass secrets with --env K=V (applied to the child, never
# recorded) and list their literal values, one per line, in the
# BW_VERIFY_REDACT environment variable — every occurrence is replaced with
# [REDACTED] in the recorded command, the recorded output AND the echoed
# output. A command whose ARGV carries a credential must not come through
# here at all: argv is recorded verbatim by design.
#
# magpie-ctf #85 lessons held here: the step number is claimed EXCLUSIVELY
# (two concurrent steps can never reuse one evidence name), the run
# directory is canonicalised and marker-checked before anything is written,
# and the helper refuses a directory it cannot prove belongs to a verify
# run.
set -u
umask 077

die_usage() {
    echo "usage: step.sh <run-dir> <label> [--env K=V]... -- <command...>" >&2
    exit 64
}

run_dir=${1:-}
label=${2:-}
[ -n "$run_dir" ] && [ -n "$label" ] || die_usage
case $label in
    ''|*[!A-Za-z0-9._-]*|.*)
        echo "step: label must be letters, digits, dots, hyphens, underscores (got: $label)" >&2
        exit 64
        ;;
esac
shift 2

# --- prove this is one of our run directories (canonicalised) -------------------
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(git -C "$here" rev-parse --show-toplevel) || exit 64
repo=$(cd "$repo" && pwd -P)
run_dir=$(cd "$run_dir" 2>/dev/null && pwd -P) || {
    echo "step: $1 is not a directory" >&2
    exit 64
}
case $run_dir in
    "$repo"/.verify/*) ;;
    *)
        echo "step: $run_dir is not under $repo/.verify/ — refusing to write evidence into an unowned path" >&2
        exit 64
        ;;
esac
[ -f "$run_dir/run.json" ] || {
    echo "step: $run_dir carries no run.json marker — not a verification run; refusing" >&2
    exit 64
}

# --- parse --env pairs, keeping the command untouched ---------------------------
nenv=0
# sentinel-rotation: while the sentinel sits at the back, every rotation
# preserves cyclic order, so when it surfaces at the front and is dropped
# the list reads K=V ... command args — `env` then applies the pairs and
# runs the command with the pairs' values never entering the recorded argv.
sentinel=$(printf '\003bw-step-end\003')
set -- "$@" "$sentinel"
seen_sep=0
while [ "$1" != "$sentinel" ]; do
    if [ "$1" = "--" ] && [ "$seen_sep" -eq 0 ]; then
        seen_sep=1
        shift # the separator: consumed, not rotated
        continue
    fi
    if [ "$1" = "--env" ] && [ "$seen_sep" -eq 0 ]; then
        [ $# -ge 3 ] || die_usage # pair + sentinel must remain
        nenv=$((nenv + 1))
        pair=$2
        case $pair in
            *=*) ;;
            *) echo "step: --env needs NAME=VALUE (got: $pair)" >&2; exit 64 ;;
        esac
        shift 2
        set -- "$@" "$pair"
        continue
    fi
    if [ "$seen_sep" -eq 0 ]; then
        echo "step: unexpected argument before --: $1" >&2
        die_usage
    fi
    # a command argument: rotate it behind the sentinel
    arg=$1
    shift
    set -- "$@" "$arg"
done
shift # the sentinel
[ $# -gt "$nenv" ] || {
    echo "step: no command given" >&2
    exit 64
}

# --- claim the step number EXCLUSIVELY -------------------------------------------
# The claim is the NUMBER slot (a count-plus-retry noclobber), so numbering
# stays monotonic across labels while two concurrent steps can never share
# one evidence name: the loser of slot NN claims NN+1.
logs=$run_dir/logs
mkdir -p "$logs" "$logs/.claims"
seq=$(( $(find "$logs/.claims" -name '[0-9]*' 2>/dev/null | wc -l | tr -d ' ') + 1 ))
base=
while :; do
    claim=$(printf '%s/.claims/%02d' "$logs" "$seq")
    if (set -C; : >"$claim") 2>/dev/null; then
        base=$(printf '%s/%02d-%s' "$logs" "$seq" "$label")
        break
    fi
    seq=$((seq + 1))
    [ "$seq" -le 99 ] || {
        echo "step: more than 99 recorded steps; refusing" >&2
        exit 64
    }
done

# --- the redaction pass (literal substring replace, never regex) -----------------
# The literals travel in the ENVIRONMENT (ENVIRON), not via `awk -v`: BSD
# awk refuses newline-bearing -v assignments, and a redaction pass that
# silently fails is worse than none (the magpie-ctf #85 lesson).
scrub_file() {
    [ -n "${BW_VERIFY_REDACT:-}" ] || return 0
    awk '
        BEGIN { n = split(ENVIRON["BW_VERIFY_REDACT"], L, "\n") }
        function scrub(s, i, j, l) {
            for (i = 1; i <= n; i++) {
                l = L[i]
                if (l == "") continue
                while ((j = index(s, l)) > 0)
                    s = substr(s, 1, j - 1) "[REDACTED]" substr(s, j + length(l))
            }
            return s
        }
        { print scrub($0) }
    ' <"$1" >"$1.scrubbed" && mv "$1.scrubbed" "$1"
}

# --- record the command (argv boundaries preserved) ------------------------------
tmp_cmd=$base.cmd.tmp
{
    printf 'label=%s\n' "$label"
    printf 'env_keys='
    j=0
    for a in "$@"; do
        j=$((j + 1))
        [ "$j" -le "$nenv" ] || break
        [ "$j" -gt 1 ] && printf ','
        printf '%s' "${a%%=*}"
    done
    printf '\n'
    # one argv element per line: word boundaries are unambiguous by construction
    words=0
    for a in "$@"; do
        words=$((words + 1))
        [ "$words" -le "$nenv" ] && continue
        printf '%s\n' "$a"
    done
    printf 'words=%d\n' "$((words - nenv))"
} >"$tmp_cmd"
scrub_file "$tmp_cmd"
mv "$tmp_cmd" "$base.cmd"

# --- run it ----------------------------------------------------------------------
tmp_out=$base.out.tmp
code=0
if [ "$nenv" -gt 0 ]; then
    env "$@" >"$tmp_out" 2>&1 || code=$?
else
    "$@" >"$tmp_out" 2>&1 || code=$?
fi
scrub_file "$tmp_out"
mv "$tmp_out" "$base.out"
printf '%d\n' "$code" >"$base.code"

cat "$base.out"
printf '[step %s exit=%d]\n' "$(basename "$base")" "$code"
exit "$code"
