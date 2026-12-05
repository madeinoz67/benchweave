# BenchWeave architecture map

The repo component map — what each subsystem owns (moved here from CLAUDE.md §1).

| Subsystem | Packages | What it owns |
|---|---|---|
| Control core | `src/benchweave/control/` | Admission (documents, semantics, binding, policy), the executor, the safe-transition engine, the run coordinator |
| State | `src/benchweave/state/` | The single-writer SQLite store, migrations, the one-coordinator file hold |
| Contracts | `src/benchweave/contracts/` | Architecture contract models and schema bindings |
| Registry | `src/benchweave/registry/` | Local registry admission, package locks, resolver, authenticity |
| Host / plugins | `src/benchweave/host/` | The device-plugin ABI, host services, the OTDP bridge |
| Interfaces | `src/benchweave/interfaces/` | MCP (17 vendored-exact `stg_v1` tools), REST, identity, the app/worker |
| Presentation | `src/benchweave/presentation/` | The device-page presentation surface: attachment validation (`admission.py`), the class-reference derivation and its typed refusals (`classref.py`), the gateway-owned panel registry (`panels.py`) |
| Content & vendoring | `src/benchweave/content/`, `vendoring.py` | Exact-byte JSON documents, packaged-first vendored-asset resolution |
| CLI | `src/benchweave/cli/` | The operator command surface (lifecycle, doctor, demo, evidence, at-rest, retention, dispose) and its output renderer |
| Standards tooling | `src/benchweave/standards/` | In-tree standards verbs: check, coverage, dependency, export, manifest, matrix, promotion, repin and train-window |
| Supervision | `src/benchweave/supervision.py`, `src/benchweave/interfaces/supervision.py` | Process-level supervision: pidfile identity, the stop doorbell and the supervision journal shared by the daemon and the CLI |
| Qualification & trial | `src/benchweave/qualification.py`, `src/benchweave/trial.py` | Protective-path responsiveness qualification and the untrusted-trial isolation gate |
| Measurement model | `src/benchweave/measurement/`, `src/benchweave/performance.py` | Pure functions over OTDP datasets, plus the PRD §6 performance measurement surfaces |
