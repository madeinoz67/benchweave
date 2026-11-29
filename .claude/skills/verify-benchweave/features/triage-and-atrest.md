# Triage and at-rest care

When something looks wrong the operator triages read-only (doctor, logs);
around the live gateway the operator cares for the store at rest (backup,
restore, verify) and its lifecycle (retention projection, audited
disposition, the retained-evidence generator).

## Sub-features

- `doctor` — seven typed read-only checks; `unknown` also exits 1.
- `logs` — tail the named log destination (env file refused).
- `backup`/`restore` — verified snapshot and swap-in.
- `verify` — manifest digests + store integrity.
- `retention` — read-only disposal/growth projection.
- `dispose` — audited disposition (dry run by default).
- `evidence` — generate/index the retained evidence tree.

## How to get to it (user POV)

- `benchweave doctor|logs --data-dir <dir>`.
- `benchweave backup --data-dir <dir> --out F`; `restore --archive A
  --data-dir <dir>`; `verify --data-dir <dir>`.
- `benchweave retention --data-dir <dir>`; `dispose --data-dir <dir>`;
  `evidence --dest D …`.

## Driving it with the gateway harness

Preconditions: launched run (doctor/logs/retention work while live);
backup/restore/verify want the gateway STOPPED (do them after cleanup,
against a SECOND run's data dir, or accept the typed refusal as the proof).

- Doctor while live, recorded: `step.sh "$run_dir" doctor --
  uv run --no-sync benchweave doctor --data-dir "$data_dir" --json` →
  exit 0, every check row `pass`. (It takes no hold and writes nothing;
  the ro store probe may materialize empty `-shm`/`-wal` sidecars — that
  is its own at-rest behaviour, disclosed.)
- Doctor unknown-fails: an `unknown` row also exits 1 — scripts must not
  read an unverifiable pidfile as healthy. On a stopped, cleaned run the
  recorded refusal is the proof of that posture.
- Logs, recorded: `step.sh "$run_dir" logs -- uv run --no-sync benchweave
  logs --data-dir "$data_dir" --lines 20 --json` → the tail of
  `<dir>.log` (the manifest's `log` path). Asking for the env file as the
  destination is refused typed — record that refusal once.
- Backup after cleanup (the store is then at rest and intact — but cleanup
  removed the scratch; so back up BEFORE cleanup into evidence, or run a
  dedicated second run for at-rest proofs):
  `backup --data-dir "$data_dir" --out "$run_dir/logs/backup.bwtar"` →
  exit 0, archive in evidence; then `verify --data-dir "$data_dir"` →
  exit 0 iff clean.
- Verify an archive: `verify --data-dir <unpacked-or-restored dir>` — any
  archive verifies.
- Retention, recorded (read-only, works live): `retention --data-dir
  "$data_dir" --json` → exit 0 with the projection; the store is
  unchanged (a second read returns the same numbers).
- Dispose stays a DRY RUN without `--execute`: record the dry-run
  projection; never `--execute` against a run you still need. The archive
  tier (`--archive-target`) verifies-and-skips on re-run.
- Evidence generator (fixture-driven, no gateway): `evidence --dest
  "$run_dir/logs/evidence-tree" --count 2 --json` → exit 0 and the tree
  exists in evidence.

## Gotchas

- Backup/restore/refusal semantics are at-rest: a live gateway holds the
  store, and the typed refusal is the correct observed behaviour — record
  it rather than forcing the operation.
- `restore` SWAPS the data directory in — never point it at the run's live
  data dir; use a scratch copy.
- `logs` with no pidfile post-mortems `<dir>.log`; the env file is refused
  as a destination because it is a credential file.
- `dispose --execute` deletes tier data after its audit trail — it is the
  one command in this map a verification run should only ever DRY RUN.
- `doctor` is triage, not a lock: a gateway can start between the check
  and a gated action.
