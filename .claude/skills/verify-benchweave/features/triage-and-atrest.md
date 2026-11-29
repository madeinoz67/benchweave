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

Preconditions: launched run (doctor/logs work while live). EVERY at-rest
verb — report, retention, backup, restore, verify, dispose — REFUSES while
a live gateway holds the store ("refusing: the store is held by gateway
…", an flock-based holder check). The drivable window for all of them is
ONE sequence: product `stop` → at-rest proofs → `cleanup` (a clean stop
removes the pidfile; cleanup's own stop then records the noop and
proceeds).

- Doctor while live, recorded: `step.sh "$run_dir" doctor --
  uv run --no-sync benchweave doctor --data-dir "$data_dir" --json` →
  exit 0, every check row `pass`. (It takes no hold and writes nothing;
  the ro store probe may materialize empty `-shm`/`-wal` sidecars — that
  is its own at-rest behaviour, disclosed.)
- The at-rest refusal itself is a proof: run ONE at-rest verb while live
  and record the typed refusal (exit 1, the holder message naming the
  gateway and pid) — that is the holder check working.
- Logs, recorded (works live): `step.sh "$run_dir" logs -- uv run
  --no-sync benchweave logs --data-dir "$data_dir" --lines 20 --json` →
  the tail of `<dir>.log` (the manifest's `log` path). Asking for the env
  file as the destination is refused typed — record that refusal once.
- Open the at-rest window, recorded: `step.sh "$run_dir" stop --
  uv run --no-sync benchweave stop --data-dir "$data_dir"` → exit 0.
- Retention, recorded (at-rest): `retention --data-dir "$data_dir"
  --json` → exit 0 with the projection; a second read returns the same
  numbers (the projection never migrates the store).
- Backup into evidence, recorded (at-rest): `backup --data-dir
  "$data_dir" --out "$run_dir/logs/backup.bwtar"` → exit 0; the out path
  is a DIRECTORY the command creates holding `backup-<stamp>/`. VERIFY
  NAMES THE ARCHIVE, not the bare data dir — `verify --data-dir
  "$run_dir/logs/backup.bwtar"/backup-*` → `ok: True`, exit 0. (The bare
  form refuses typed — "verify needs a backup archive or a restored data
  dir" — itself a recordable refusal; a fresh out dir holds exactly one
  archive, so the glob is unambiguous.)
- Dispose stays a DRY RUN without `--execute`: record the dry-run
  projection; never `--execute` against a run you still need. The archive
  tier (`--archive-target`) verifies-and-skips on re-run.
- Evidence generator (fixture-driven, needs no gateway; `evidence` is a
  COMMAND GROUP — the flags live on the subcommands):
  `step.sh "$run_dir" evidence-runs -- uv run --no-sync benchweave
  evidence runs --dest "$run_dir/logs/evidence-tree" --count 2 --json` →
  exit 0 and the tree exists under `logs/evidence-tree/runs/`; optionally
  `evidence index --dest "$run_dir/logs/evidence-tree" --json` writes the
  digest index.
- Close the window: `cleanup.sh "$run_dir"` → exit 0, evidence intact.

## Gotchas

- The at-rest verbs REFUSE while live (flock holder): never write a
  back-to-back live sequence for them — the stop→at-rest→cleanup window is
  the drivable shape, and the live refusal is itself recordable evidence.
- `restore` SWAPS the data directory in — never point it at the run's live
  data dir; use a scratch copy.
- `logs` with no pidfile post-mortems `<dir>.log`; the env file is refused
  as a destination because it is a credential file.
- `dispose --execute` deletes tier data after its audit trail — it is the
  one command in this map a verification run should only ever DRY RUN.
- `doctor` is triage, not a lock: a gateway can start between the check
  and a gated action.
