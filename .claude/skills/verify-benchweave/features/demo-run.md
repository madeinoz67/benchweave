# Demo and report

The built-in demonstration drives a complete, real workflow against the
LIVE gateway over the same REST surface any client uses: it admits a
fixture document, resolves a binding, runs the preflight, starts a run and
cross-checks the event stream. Afterwards the report command reads that
run's evidence from the store at rest. A verify run uses the demo to put a
bench and a run into an otherwise empty store.

## Sub-features

- `demo-gateway` — the live drive (never labelled a simulation).
- `report` — run evidence from the store at rest.
- `demo-scratch` — the ephemeral fresh-install simulation (no gateway).

## How to get to it (user POV)

- `benchweave demo --gateway <url> --token <t> [--timeout S] [--fixtures D]`.
- `benchweave report --data-dir <dir> [--bench B] [--out F]`.

## Driving it with the gateway harness

Preconditions: launched run; a CONTROL-tier token
(`uv run --no-sync benchweave token --data-dir "$data_dir" --scope
stg:control`), exported in `BW_VERIFY_REDACT`.

- The drive, recorded with the token via env only:
  `step.sh "$run_dir" demo --env BENCHWEAVE_TOKEN="$CTOKEN" --
  uv run --no-sync benchweave demo --gateway "$base_url" --json` → exit 0;
  the payload names `mode: gateway`, `simulation: false`, the `bench_id`
  and the `run_id`. Export those two ids for the page drives.
- The result landed (second read): `status --gateway … --json` now lists
  the bench (bench-inventory.md's post-demo assertions), and the UI run
  page reaches a terminal state with an outcome.
- The report, recorded — IN THE AT-REST WINDOW, not while live (a live
  holder REFUSES `report`: "refusing: the store is held by gateway …").
  The drivable window is: product `stop` → at-rest proofs → `cleanup`:
  `step.sh "$run_dir" stop-before-report -- uv run --no-sync benchweave
  stop --data-dir "$data_dir"` → exit 0, THEN
  `step.sh "$run_dir" report -- uv run --no-sync benchweave report
  --data-dir "$data_dir" --json` → exit 0; the report references the
  demo's run (filter with `--bench "$bench_id"` to scope it). Finish with
  `cleanup.sh "$run_dir"` (a clean stop removed the pidfile; cleanup's
  own stop records the noop and proceeds). `--out "$run_dir/logs/
  report.txt"` writes the human rendering into evidence.
- Fresh-install simulation (optional, no gateway):
  `demo --scratch "$data_dir-demo" --keep --json` → exit 0 and a payload
  labelled `simulation: true`; the scratch is your own to remove (it is
  NOT the run's data dir — do not point cleanup at it).

## Gotchas

- `--gateway` mode NEEDS the control tier; an observe token is refused —
  mint with `--scope stg:control`.
- The demo's run takes time (`--timeout`, default from the library): on a
  slow machine raise it rather than reading a timeout as a failure.
- `report` reads AT REST and REFUSES while a live gateway holds the store:
  run it in the stop→at-rest→cleanup window documented above, never
  back-to-back with the live demo drive (that sequence is a typed refusal,
  not a pass).
- The demo bench stays in the store after the run reaches terminal state;
  a second demo against the same gateway creates another run — expected.
- Never drive `demo --gateway` against anything but this run's gateway.
