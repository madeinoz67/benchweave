# BenchWeave Operator Guide

Everything an operator needs to install, run, and care for a BenchWeave
gateway: written from the **shipped** commands. Every `benchweave ...`
line below was verified against the installed CLI's `--help` output and is
copy-pasteable; the automated form of this guide is
`tests/integration/test_clean_install.py`, which drives the exact
setup → demo → report → backup → damage → restore → verify flow against a
wheel-installed `benchweave` binary.

Steps marked **[interactive]** open a Textual view when run on a TTY. They
fall back to plain text (or JSON with `--json`) when piped. The guide's
machine paths are what the test pins.

## 1. Install

From a checkout (development):

```sh
git clone <your-benchweave-checkout>
cd BenchWeave
uv sync                # dev environment (UV_PROJECT_ENVIRONMENT=venv)
uv run benchweave --version
```

From a built wheel (a clean install):

```sh
uv build                                        # dist/benchweave-<version>-py3-none-any.whl
uv venv /opt/benchweave-venv
uv pip install --python /opt/benchweave-venv/bin/python dist/benchweave-*.whl
/opt/benchweave-venv/bin/benchweave --version
```

The wheel is self-contained for the gateway runtime: the vendored contract
corpora and the BenchWeave simulator plugins ship inside it (under
`benchweave/_vendored/`). The fixture lattice is **not** in the wheel. It
is operator-supplied input (`--fixtures` or `BENCHWEAVE_FIXTURES`; see
§4 Demo and §11 Troubleshooting).

### Second-install reuse

A second clean installation reuses the same published packages. It does
not touch plugin source. Install the **same built wheel** into a second
fresh venv. Make sure the vendored plugin trees are byte-identical to the
first install, and to the checkout's `plugins/benchweave/` (the
zero-plugin-source-changes proof). Then repeat the demo from install two
with the same fixtures:

```sh
uv venv /opt/benchweave-venv-two
uv pip install --python /opt/benchweave-venv-two/bin/python dist/benchweave-*.whl
/opt/benchweave-venv-two/bin/benchweave --version

# Resolve SITE_* only after the installs above — earlier, the glob stays literal.
SITE_ONE="$(echo /opt/benchweave-venv/lib/python*/site-packages)"
SITE_TWO="$(echo /opt/benchweave-venv-two/lib/python*/site-packages)"
(cd "$SITE_ONE/benchweave/_vendored/plugins/benchweave" \
    && find . -type f ! -name '*.pyc' -print0 | sort -z | xargs -0 shasum -a 256) > /tmp/plugins-one.sha256
(cd "$SITE_TWO/benchweave/_vendored/plugins/benchweave" \
    && find . -type f ! -name '*.pyc' -print0 | sort -z | xargs -0 shasum -a 256) > /tmp/plugins-two.sha256
diff /tmp/plugins-one.sha256 /tmp/plugins-two.sha256 \
    && echo "install two reuses install one's plugin packages byte-for-byte"

(cd plugins/benchweave \
    && find . -type f ! -name '*.pyc' -print0 | sort -z | xargs -0 shasum -a 256) > /tmp/plugins-repo.sha256
diff /tmp/plugins-one.sha256 /tmp/plugins-repo.sha256 \
    && echo "the shipped trees are the checkout's plugin sources verbatim"

/opt/benchweave-venv-two/bin/benchweave demo \
    --scratch /tmp/demo-two --keep --fixtures /path/to/fixtures/execution --json
```

An empty `diff` (exit 0, the echo confirms) is the reuse evidence. The
second install resolved the same package bytes as the first. It shipped
the sources verbatim. No plugin source was modified to repeat the demo.

## 2. Setup: the data directory

```sh
benchweave setup --data-dir /var/lib/benchweave
```

Creates `<data-dir>/state.sqlite` (migrations applied as at app boot),
`<data-dir>/content/`, and the 0600 credential file
`<data-dir>/benchweave.env` holding the generated gateway secret. A store
that refuses to open with `refuse_newer_schema:` was written by a NEWER
gateway. Downgrade is refused. Open it with a gateway that knows the
schema. The secret is never printed unless you opt in:

```sh
benchweave setup --data-dir /var/lib/benchweave --show-secret --json
```

On Windows, mode bits do not reach a file's access list, so `setup` does the
equivalent instead. `setup` creates `benchweave.env` in a private staging
directory. It strips inherited entries. It grants the file to the account
running `setup` alone. Only then does it give the file the secret and move
it into place, so no other account can open it at any point. Check it with
`icacls <data-dir>\benchweave.env`, which should list
one entry. Run the gateway under that same account. On a volume with no
access lists (FAT, exFAT) `setup` refuses rather than write a secret it cannot
protect. Only the credential file is restricted. The rest of the data
directory keeps whatever access its location gives it, so choose that
location as you would on Linux.

`--data-dir` can come from `BENCHWEAVE_DATA_DIR` instead of the flag. This
is true for `setup`, `backup`, `restore`, `report`, `retention`, `dispose`,
`verify`, `serve`, `start`, `stop`, `restart`, `status`, `service
install`, `doctor`, and `logs`. Most commands take `--json` for the stable
machine contract. `serve`, `start`, `restart`, and `service install` do
not.

### Optional: admitting transport providers (`transport-settings.json`)

A descriptor may declare a transport provider (a pinned, reviewed
provider contract — OTDP 0.2.2 `transport-providers.md`). The gateway
refuses such a descriptor unless the operator has admitted its contract
through an optional `transport-settings.json` placed in the fixtures
directory (beside `bench.json` and `commissioning.json`):

```json
{
  "config_version": "1",
  "admitted": [
    {
      "id": "urn:otdp:transport-provider:reference-hid:1.0.0",
      "version": "1.0.0",
      "sha256": "<64-hex digest of the reviewed contract bytes>",
      "feature_id": "otdp.transport.reference-hid/1.0.0",
      "document": "providers/reference-provider.json"
    }
  ],
  "connections": [
    {"connection_key": "power_meter", "provider_id": "urn:otdp:transport-provider:reference-hid:1.0.0"}
  ]
}
```

The gateway validates the document at startup, before any lattice
admission: `document` names a settings-relative file whose bytes must hash
to the admitted `sha256` and validate as a provider contract. Your
admission record and the reviewed bytes are one act. The surface carries
IDENTITY ONLY: there is no field for an endpoint, path, process,
credential, or secret, by schema rather than by policy. An approval that
has expired (`approval.expires_at` in the contract, judged at startup) is
not an admitted contract. Re-admit the renewed bytes.

Run admission reads this same settings document: each run's spool resolves
a descriptor's pinned provider contract beside it and threads the fixtures
directory's `transport-settings.json` with a fresh wall stamp, so a
provider-declaring lattice executes under the admissions recorded here.
Bootstrap and the run path apply one standard.

### The commissioned endpoint (`provider-connections.json`)

A settings document that binds any connection needs the endpoints
document. Put `provider-connections.json` in the fixtures directory,
beside `transport-settings.json`. It binds each connection key to one
USB interface, and nothing else.

```json
{
  "config_version": "1",
  "connections": [
    {
      "connection_key": "power_meter",
      "usb": {
        "vendor_id": 1027,
        "product_id": 24593,
        "serial": "FT-DEMO-0042",
        "interface": 1
      }
    }
  ]
}
```

The schema permits no other field. A URL, a path, a host, a port, a
credential, and a process reference are all invalid. The serial number
is mandatory. A serial number makes the identity unambiguous when two
devices of the same model are on the bus. Devices with no readable
serial number cannot serve provider transport in this release.

The gateway refuses these documents with the `connections_schema:`
prefix:

- a settings document that binds connections when no endpoints document
  is present;
- one connection key bound to two USB identities;
- two connection keys bound to one USB interface (an interface serves
  one client);
- an endpoint for a connection key that the settings document does not
  bind.

The endpoint is the one grantable fact: "this logical connection is that
physical USB interface". The promotion of this fact into the
commissioning document is a later change. It does not affect what this
document can grant.

### The provider runtime and the approval window

The FTDI provider transport needs pyftdi. Install it with
`pip install "benchweave[provider]"`. A provider lattice on an install
without it refuses `provider_runtime_backend_missing:` at startup. The
install does not carry USB backends on benches without USB devices.

The run window must fit inside the contract approval. The gateway
refuses a run when `now + max_body_ms + max_protection_ms` is later than
the contract's `approval.expires_at`. The refusal prefix is
`provider_grant_window_exceeded:`. A run whose window ends at exactly
the approval time is valid. An approval that cannot be judged refuses
the run.

Other refusals a provider lattice can meet at run start:

- `provider_grant_endpoint_absent:` — the connection key has no endpoint;
- `provider_grant_endpoint_conflict:` — two keys share one endpoint;
- `provider_runtime_op_unsupported:` — the contract declares an op the
  runtime does not carry (the contract is newer than the runtime);
- `provider_runtime_device_unavailable:` — the USB device did not open
  (absent, busy, or no permission).

## 3. Serve: run the gateway

`serve` composes the gateway from the environment and runs it under
uvicorn in the **foreground** (daemonization belongs to the service
manager; see §9). The short form names the data directory, and `serve`
finds the store and the secret there:

```sh
benchweave serve --data-dir /var/lib/benchweave --host 127.0.0.1 --port 8125
```

Set `BENCHWEAVE_ENV` to `production` in the process environment or in
the env file (below). `serve` reads:

| Variable | Meaning |
|---|---|
| `BENCHWEAVE_DB` | Path to the store (`<data-dir>/state.sqlite`). Give it, or let a named data directory derive it (below). |
| `BENCHWEAVE_SECRET` | The gateway secret (the one `setup` wrote). |
| `BENCHWEAVE_ENV` | `production` arms the secret posture (below). |
| `BENCHWEAVE_HOST` / `BENCHWEAVE_PORT` | Bind address and port (also `--host` and `--port`; loopback + 8125 by default). |
| `BENCHWEAVE_FIXTURES` | Fixture lattice directory (see §4). |
| `BENCHWEAVE_REGISTRY_DIR` | Fixture registry root (default: the repository registry). |
| `BENCHWEAVE_MAX_DATASET_BYTES` | Per-run capture-byte ceiling; **required for adapter-bridge runs** (see below). |
| `BENCHWEAVE_MAX_EVENT_BATCH` | Per-run event-landing batch ceiling; **required for adapter-bridge runs** (see below). |
| `BENCHWEAVE_UI` | Compose the browser UI at `/ui` (default: on; `0`/`false`/`off` disables it — the routes are absent, not stubbed). |
| `BENCHWEAVE_UI_LOGIN_CODE_TTL_MS` | Login-code lifetime (default 60000). |
| `BENCHWEAVE_UI_SESSION_TTL_MS` | Browser-session lifetime ceiling (default 28800000, 8 h). |
| `BENCHWEAVE_UI_MAX_BRIDGES_PER_SESSION` | Live event-stream bridges per browser session (default 4). |

### Locate the store: the data-dir locator

The locator order is: the `--data-dir` flag first, `BENCHWEAVE_DATA_DIR`
second, then the parent of a set `BENCHWEAVE_DB` (the legacy path). When
a data directory is named and `BENCHWEAVE_DB` is unset, `serve` derives
the store as `<data-dir>/state.sqlite`. A named data directory without a
store refuses and names `benchweave setup`: a typo must not silently
create a fresh store. A `--data-dir` that disagrees with a set
`BENCHWEAVE_DB` refuses with `serve_locator_conflict:`. Pass one
locator, not two that disagree. A set-but-empty `BENCHWEAVE_DB` refuses
with `serve_locator:`. On the legacy path a missing store is
created fresh. That path keeps its old behavior.

### The env file: `<data-dir>/benchweave.env`

With a data directory named, `serve` reads
`<data-dir>/benchweave.env` before it composes the gateway. This is the
0600 credential file that `setup` writes (§2). You may hand-add
allowlisted service keys to it. Each key applies set-if-not-set. An
explicit process environment always wins.

The file may carry `BENCHWEAVE_SECRET`, `BENCHWEAVE_ENV`,
`BENCHWEAVE_FIXTURES`, `BENCHWEAVE_REGISTRY_DIR`, `BENCHWEAVE_UI`, and
the quota keys the gateway reads. `BENCHWEAVE_DATA_DIR`, `BENCHWEAVE_DB`,
`BENCHWEAVE_HOST`, and `BENCHWEAVE_PORT` never come from the file, each
for its own reason. The locator finds the file, the directory derives
the store, and the bind is read before the file loads. An unknown key
refuses, and the refusal lists the allowed keys.

Lines are `KEY=VALUE`. Blank lines and full-line `#` comments are
skipped. A value may sit in one pair of single or double quotes, and
`serve` removes that pair. There is no variable expansion.

A malformed line, a duplicate key, or an empty value refuses with a
typed `env_file:` message. Whitespace directly after `=`, a control
character in a value, and non-UTF-8 bytes refuse the same way. The
message names the path, the line, and the problem. It never shows the
value.

On POSIX, a file that gives group or other access refuses. Keep the
file at mode 0600 (a 0700 file also loads). When a data directory is
named and the file is absent, `serve` prints one note on stderr and
continues. On success it prints one stderr line with the applied key
names and the path, never a value.

The legacy path also loads the file when it sits beside the store. It
stays silent when the file is absent.

### The browser UI

First make a bearer token. The token is the credential that the UI login
needs:

```
benchweave token --data-dir <data-dir>
```

The command prints the token. It reads the signing secret from the data
directory and it never prints the secret. By default the token holds the
observe scope, which reaches every page in the UI, and it expires after
12 hours. Use `--scope` to add a scope. Use `--ttl-mins` to change the
expiry.

Keep the token out of logs and shell history. A token that leaks is a
token that another person can use until it expires.

Then use `benchweave ui-login` to get a login URL. Give it the token:

```
benchweave ui-login --gateway-url http://127.0.0.1:8125 --token <token>
```

Open the URL in a browser. The URL expires after 60 s and it works one
time only. The session ends when you log out, when it expires, or when
the gateway restarts.

The UI shows this data:

- the bench list, and one page per bench (its devices and its events);
- one page per device (the descriptor data and the plugin pages);
- one page per run (the state, the outcome and the terminal record);
- one page per request id (the run that the request accepted);
- one page per evidence record, per document and per artifact.

The artifact download gives the bytes after the digest check. Pages that
you do not have scope for show a refusal row, not the data. When a
gateway operation fails, the page shows the failure code, the
correlation id and the next action. (A session refusal — no session,
or an expired one — shows the refusal row without a correlation id:
nothing reached the gateway operations layer, so there is no failure
diagnostic to join.)

A device page shows reading tiles. A tile fills only with data that the
gateway kept: telemetry observations from runs that bound the device.
The tile shows the value, the quality, the time of the observation, and
the run that kept it. A tile with the stale mark shows a kept
observation that is older than the window the device descriptor
declares; the value is still correct for the time shown. No tile shows
a live value. When no kept observation exists for a parameter, the tile
shows "Unavailable". Values that a run read during its steps are not
kept, so they never fill a tile.

The lease controls, the run controls, and the change flow are in the
UI.

**Take a lease.** Enter a duration in milliseconds. Then select **Take
lease**. The field starts at the largest duration that you can take.
That duration is the smaller of two values: the maximum lease of the
gateway, and the time that your session has left. The default maximum
lease is 6 hours (21600000 ms). A ruling set this default. The gateway
publishes the exact maximum in its limits.

**Renew a lease.** Select **Renew** to extend the lease before it
expires. The duration field starts at the duration that you requested
for the lease.

**Release a lease.** Select **Release** to release the lease before it
expires.

**The lease facts.** The panel shows the holder, the expiry time, and
the remaining time. It shows `expired` after the expiry time passes.
It shows `held by another caller` when another caller holds the live
lease.

**Expiry warnings.** The panel warns you before the lease ends. A
warning appears when the remaining time falls to 20 percent of the
lease duration, or to 2 minutes, whichever is larger. A critical
warning appears when the remaining time falls to 5 percent of the
lease duration, or to 30 seconds, whichever is larger. At the default
6-hour maximum, the warning appears at 72 minutes remaining. The
critical warning appears at 18 minutes remaining.

The warning tells you that the safe transition will end manual work on
the bench at the expiry time. It shows the renew action. You can
dismiss a warning message. The critical warning stays until you renew
or release the lease.

The panel refreshes itself. The usual interval is the value of
`BENCHWEAVE_UI_PANEL_POLL_MS` (30000 ms by default). Inside a warning
the panel refreshes 6 times as often. Inside a critical warning it
refreshes 30 times as often.

**The session warning.** A warning about the session appears on every
page. It uses the same rule: the warning appears when the session has
20 percent of its time left, or 2 minutes, whichever is larger. The
warning states the session expiry time. It tells you that the leases
of this session cannot be renewed after the session ends. It gives
the action: run `benchweave ui-login` again for a longer session.

**The session bound.** A lease cannot end after the session that
holds it ends. When a lease duration would end after the session
ends, the gateway refuses it. When every legal duration would end
after the session ends, the take and renew controls show as disabled.
The note under the control states the session expiry time and the
action: run `benchweave ui-login` for a longer session. A duration
that ends exactly at the session expiry is legal.

**No lease held.** When your session holds no lease for the bench,
the page shows the banner "NO CONTROLLER LEASE · ACTIONS CANNOT BE
AUTHORISED". The renew and release controls do not show. The take
control shows, so you can take a lease.

**Observe-tier sessions.** An observe-tier session cannot change
anything. All lease controls show as disabled with the reason "No
lease or policy authority". The run controls and the change controls
show the same way.

**Leases from other tools.** The panel shows only the leases that
this browser session took. A lease that you took with a REST client
or the MCP tools does not show in the panel. The take control stays
available. The gateway gives a conflict refusal for a second live
lease on a bench.

Nothing renews the lease in the background. Renew the lease before it
expires.

**Stage a run.** The staging panel is on the bench page, under the lease
controls. To stage a binding, enter its sha256 digest in the field. Then
select **Stage binding**. The digest has 64 hexadecimal characters. The
field offers binding digests that the bench's own event history pins. The
interface has no binding enumeration.

After you stage a binding, the panel shows the staged digest, and its
request id when the gateway knows it. To stage a different binding,
enter its digest. Then select **Re-stage**. A new staging clears the
recorded check.

**Run the preflight.** The start control stays disabled until a
preflight returns for the current staged set. Select **Run preflight**
to send the staged set to the check. The panel then shows the verdict:
valid, or invalid with the finding count. If you stage a different
binding, the recorded check clears. The **Run preflight** control
returns.

**Arm the staged set.** A staged procedure that energises no output
needs no arm. Its start is one action. You must arm a staged procedure
that energises an output before the start. Select **Arm staged set**.
The gateway composes the confirm text from the binding and procedure
documents. The text names every energised output, with its values and
its channel target.

The text says exactly what the run will energise. Select **Confirm:
Start run** one time to start the run. To clear the armed state, select
**Cancel** beside the confirm. The staged binding and the recorded
check stay.

**The attention window.** A manual procedure has an attention bound:
the sum of its maximum body time and its maximum protection time. The
bound must not exceed the smaller of the remaining lease time and the
remaining session time. A bound that equals the window is allowed. When
the bound exceeds the window, the arm or the start refuses. The refusal
gives the action: renew the lease, or run `benchweave ui-login` for a
longer session.

**One binding, one run.** A binding document starts exactly one run.
After the start, the panel shows a row that names the run. If you
submit the same binding again, the gateway replays the run. The row
then says "Replayed run <id> — the §9 replay returned the first start;
no new run started". When you come back to the page, the row can say
"This binding already started run <id> — a resubmission replays it".

The binding document carries its own request id. The gateway uses it
for the replay, not your browser session. The panel can forget the run
after you stage a different binding, or after a gateway restart. The
replay protection stays.

**Cancel a run.** The cancel control is on the run page. You cancel a
run with one action. The gateway does not ask you to confirm it. It
needs no lease and works during a protection trip. Enter a reason, one
character minimum. Then select **Cancel run**.

After the request, the page shows the cancel-requested marker. The
marker stays until the run reports a terminal state. The run state on
the page is always the run's own report. For a run that already
reported a terminal state, the region says "This run has reported a
terminal state — there is nothing to cancel".

**Protection trips.** While a protection trip is active, the confirm
control of an energy-sourcing staged set shows as disabled. The note
under the control gives the reason: protection is active on the bench.
The disabled state comes from the bench's own trip events. The control
re-enables when the trip clears.

**A staged digest that is not a binding.** You can stage a digest that
is not a binding document. The start control then shows as disabled.
The note says the staged binding's document chain is not readable. The
panel cannot classify the staged set. To recover, stage the digest of a
valid binding document. The panel then recovers.

**Submit a change.** The administration region is on the bench page,
under the run controls. To submit a change, select the kind. Then enter
the target: its id, its version, and its sha256 digest. For a trip
reset, the fields start with the bench's own configuration. Enter a
reason, one character minimum. Then select **Submit change**. The form
carries its own request id. If you send the same form again, the
gateway returns the first change. It does not make a second change. If
you change the form and send it again with the same request id, the
gateway refuses with a conflict.

**The two-phase flow.** A change applies in two phases. First you
submit it. Then a second person approves it. The approver must not be
the person who applies the change. The approval is two things: a
stored document, and a detached token. Both come from the approver,
away from the gateway. The gateway does not make approvals, and the
approval flow is not in the UI.

**Read the change record.** Select the change id to open the change
page. The page shows the full record: the bench, the kind, the state,
the target, the expected generation, the reason, and the outcome
reasons.

**Load the approval.** On the change page, under the record, enter the
approval digest, its id, and its version. Then select **Load
approval**. The panel shows what the approval says: who approved it,
which change it binds, and the policy version. An approval that binds
a different change does not offer the apply control.

**Apply the change.** Enter the approver's detached token. Then select
**Apply change**. The token never shows again in any response. If the
approval names you, the apply control shows as disabled. The reason:
the approval must come from a principal other than the applier. The
gateway refuses a self-approval. The UI does not offer what the
gateway would refuse. When the apply succeeds, the page shows the new
generation of the bench.

**A failed or unknown change.** After a failed or unknown apply, the
bench page shows a critical alert. The alert names the change and its
reason. While the alert shows, the apply controls of the bench show as
disabled. Submit stays open: to correct the bench, submit a NEW change.
Never apply the same change again. To clear the alert, read the change
record first. Then select **Acknowledge change** in the region. An
acknowledgement is possible only for a failed or unknown change. The
region refuses it for a change that is still proposed. The
acknowledgement is for this browser session only. The gateway record
does not change.

**Changes from other sessions.** The region lists only the changes
that this browser session filed. A change that another session filed
does not show in the region. To read such a change, open the address
`/ui/changes/` followed by the change id.

**Production secret posture.** With `BENCHWEAVE_ENV=production`, `serve`
*refuses to boot*, before the store is opened and before anything touches
disk, if `BENCHWEAVE_SECRET` is unset, empty or whitespace, or a publicly
known value (the repo's test secret or the deploy example's placeholder).
Generate a real one: `openssl rand -hex 32`.

**Startup admission gate.** Before the gateway serves anything, the
fixture lattice passes the same admission gate that execution and recovery
use. Every document is decoded exactly, validated against the vendored
schemas (each OTDP device descriptor against the schema of its own
`otdp_version` pin) and pin-verified against the bench's digest lattice.
A lattice that fails refuses startup. The process exits with
`Application startup failed` and logs one `startup_admission_rejected:`
line carrying the typed reason (`schema:`, `digest_mismatch:` or
`pin_absent:`, plus the version prefixes below where a pin
misclassifies; an absent pinned file raises a `FileNotFoundError` naming
the device and digest prefix). A refused startup writes nothing to the
store, so a repair (fix the lattice, restart) starts from a
clean inventory. Under systemd the unit then restart-loops (§9). That
log line is the diagnosis surface.

**Version pins, conformance classes, and the operator acknowledgement.**
Admission classifies each device descriptor's `otdp_version` pin against
the gateway's dependency policy before schema validation. A served pin
conforms and validates against its own digest-verified bytes — the pin
does not have to be the corpus's active version. A yanked pin also
conforms; the admission record and the run's evidence stream carry a
deprecation warning naming the derived move-to. A **retained but
out-of-range** pin is **non-conforming**: the gateway can validate it
against its own retained bytes, but loads it only behind a recorded
per-device **operator acknowledgement**. The acknowledgement is a
mapping of device id to the exact OTDP pin it covers: authored in an
optional `operator-acknowledgements.json` beside the lattice documents
(`{"acknowledgements": {"<device-id>": "<otdp-version>"}}`, validated
fail-closed — a malformed file refuses startup by name), threaded to
startup and recovery admission by the shared resolution body. It binds
the pin it names, so an acknowledgement recorded for one version does
not authorise a device later re-pinned to another, and one
acknowledgement cannot cover a bench's other devices. When a
non-conforming device admits, the recorded acknowledgement (stamped
with the admission's time) appears on the admission record, on the
run's evidence stream alongside the pin and its class, and on the
device's stored row (the read surfaces derive from that row: an
acknowledged device does not re-warn on every read). A non-conforming
device is never silently shown as conforming. Without the
acknowledgement, admission refuses with
`operator_ack_required:` (carrying the `standard_nonconforming:`
classification).

The remaining pin classes refuse outright, each with the five inline
fields (standard, pinned version, supported range, derived move-to,
migration-note pointer): `retired_identifier:` (the number was used
once and is never reissued; the refusal names the next minor to
re-target to), `version_unknown:` (this corpus never carried the
version; publish it or fix the pin), and
`cross_constraint_violation:` (the bench's execution version constrains
the OTDP range its devices may pin; a pin outside it refuses naming
both versions and the constraining row's evidence. An operator
acknowledgement authorises the version window, never the execution
runtime interface). A non-conforming pin in the startup lattice without
a matching entry in `operator-acknowledgements.json` is a hard
`startup_admission_rejected:` refusal. With one, it loads flagged, and
withdrawing the file withdraws the authorisation at the next startup.

The execution lattice is itself pinned (issue #220): the bench document's
own `contract_version` selects the vendored execution corpus version all
five documents validate against — the pin's digest-verified bytes, not
the gateway's active version. Its refusals carry the same
machine-matchable vocabulary and the five inline fields:
`version_unknown:`, `retired_identifier:`, and `standard_nonconforming:`
— a non-conforming execution pin refuses outright; no operator
acknowledgement authorises it (an acknowledgement covers an otdp window,
never the execution runtime interface). A lattice that pins a non-active
execution version still validates and loads at startup — the
procedure-author story — and a run request over it is legal (issue #260,
the record lane): the run's terminal record carries and validates at the
LATTICE's own execution version, with an
`implementation_disclosure:` reason naming both versions whenever they
differ. RUNNING is an implemented-dialect fact: every run's device pins
must satisfy the COMPOSITION's cross-constraint row — the same
`cross_constraint_violation:` refusal admission raises, subject rewritten
to "this gateway runs", refused synchronously at run start (typed
`policy_denied`, before any lease is consumed) and authoritatively at the
worker. The synchronous refusal is BEST-EFFORT: it reads the binding,
bench and descriptor documents from the content store, and an UNSTORED
document skips it — that class of start stays asynchronous (202, then
`outcome_unknown` under the worker's poison guard); the worker's floor
over the full admission result is the authority. A composition version
whose standard declares no row asserts no floor — the same per-version
honest negative admission has. A stored run whose binding names a carried
execution dialect other than the active one (an era run) is terminalized
at restart recovery against its OWN version: doc-first (the stored binding
document's const), echo-judged when the doc is absent,
`interrupted`/`unknown` as recovery always prescribed. The echo is judged
three ways: carried → the era record; retired-but-RETAINED → the era
record stamped from the retained bytes (a later retirement never flips an
era run to a composition stamp and never wedges it); everything with no
retained bytes (never carried, a retired identifier, unclassifiable) is
caller data and terminalizes exactly as before. The retained bytes must
agree with their corpus pin before recovery uses them: an unpinned file
or a pin mismatch is contained, never recorded, and the log line says
which file to repair. A corpus that cannot be read (a permission, an
input/output error, a manifest that does not parse) is not a bench fact:
recovery leaves the run untouched, writes no record, and does not close
the run — the log line says what to repair, and after you repair the
corpus the next restart writes the honest record for the run. Until that
time the bench stays not available. The containment
class is an unresolvable record — a doc/echo disagreement, an
unjudgeable or const-less doc const, or retained bytes that failed their
pin — left
non-terminal (no terminal record is written) and logged
`recovery_execution_version_unresolved:`. Since issue #507 the same
restart closes the run's queue state `terminal` with
`outcome_unknown`/`unknown` and no terminal record on the wire: the
bench is bookable again, the run reads "over, evidence missing", and
the log line names the documents to repair. A contained run is not
re-judged by later restarts. RETIRED
vocabulary (an old log
grep finds it here): `execution_version_not_runnable:` was the pre-record-
lane run guard (superseded by the floor + threading above) and
`recovery_execution_version_not_runnable:` was the pre-record-lane era
skip (superseded by era terminalization).

RUNNING an unattended body is a commissioned grant, not a default (issue
#316). A run over a `gateway_owned` procedure requires that the
commissioning document carries the `unattended` mode with a PASSING
`unattended`-category evidence row; every run's window — the start time
plus the procedure's `max_body_ms` plus `max_protection_ms` — cannot end
after `commissioning.expires_at` (a window that ends exactly at expiry
admits — the contract's boundary is "cannot exceed"); and a `manual`
procedure requires a presented client lease. The same two layers enforce
it as the implemented-dialect floor: refused synchronously at run start
(typed `policy_denied`, before any lease is consumed) and authoritatively
at the worker. The refusals: `unattended_grant_absent:` (the
commissioning does not grant the unattended mode — "missing unattended
grant"), `unattended_evidence_failed:` (the mode is claimed but no
`unattended`-category evidence row passed), `qualification_expired:`,
`qualification_window_exceeded:` (the body plus the protective budget
exceeds the valid qualification interval — checked at acceptance only,
so a compliant run cannot cross expiry mid-body; the run lease stays the
binding budget), and `manual_lease_required:`. Granting unattended is a
commissioning act: re-commission the bench to add it, and the grant
covers the commissioned procedure set. The best-effort seam skip is the
floor's own: an UNSTORED bench, descriptor, procedure or commissioning
document skips the POST check, the grant included — that start stays
asynchronous and the worker's admission-path gate owns it. The seam
evaluates the grant but not its scope: `procedure_refs` containment is
the worker pin lattice's (`pin_absent:`), and a lease presented on such
a start is consumed for a run the worker will refuse — the same
disclosed shape as the unstored-binding path.

**Adapter-bridge runs and the quota seam.** A run constructs a real OTDP
bridge for a bench device only when the device's descriptor declares
`integration.mode: "adapter"` AND the device's declared `generation`
carries a registry activation record: the admin act that commissioned the
package closure (admission wrote the content-addressed cache and the
package lock; the run resolves through them, digest-pinned). Devices
without a commissioned closure, including the demo lattice's (which
declare the startup-admitted generation), run the committed simulator
plugins instead, disclosed with one `run_device_declarative_fallback:`
log line per device per run. Bridge-constructing runs additionally
**require** the two operator ceilings `BENCHWEAVE_MAX_DATASET_BYTES` and
`BENCHWEAVE_MAX_EVENT_BATCH`. If they are unset, that is a valid, loud
posture: the run refuses with `run_quota_config_absent:` before any
device opens, the worker contains the job, and the run's projection
closes terminal with `outcome_unknown`. No outcome is fabricated.
`max_capture_bytes` and `max_subscriptions` keep built-in defaults until
your bench qualification commissions values (they are not env-configured
today).

### Shutdown drain

On shutdown the gateway stops the run worker, then gives it a bounded
drain: 5 seconds for in-flight and queued runs to finish. Runs that
complete within the bound close normally. The gateway does not wait out
anything still outstanding when the bound expires. It logs one
`run worker did not drain at shutdown` line and exits, and the next
startup's recovery sweep records those runs `interrupted` with safe state
`unknown`: an honest "we do not know how this ended", never a fabricated
outcome.

> **WARNING:** RECOVERY DOES NOT TOUCH THE BENCH. VERIFY THE BENCH'S
> PHYSICAL STATE BEFORE YOU START NEW WORK.

A run whose durable record already says
it completed keeps that record; only its stale queue state is reconciled.
The worker thread is a daemon and the bound is a fixed
grace in the gateway's shutdown path, so an external service manager (§9)
remains the real limit on total shutdown time; plan restarts accordingly
when runs can exceed the grace.

### The lifecycle verbs: `start`, `stop`, `restart`

`serve` stays in the foreground. `start` runs the same gateway in the
background:

```sh
benchweave start --data-dir /var/lib/benchweave --host 127.0.0.1 --port 8125
benchweave restart --data-dir /var/lib/benchweave
```

The child sends its stderr to `<data-dir>.log`. Readiness is the pidfile:
`start` exits 0 only when the pidfile names the live child, within 30 s.
A child that dies inside the window exits non-zero and prints the log
tail. `start` refuses typed when the gateway already runs or when another
holder owns the store. A data directory with no store also refuses.

`stop` ends the gateway that serves the data directory. The plain stop
writes a stop request beside the data directory and sends SIGTERM. An
idle gateway drains, releases the store hold, and exits 0:

```sh
benchweave stop --data-dir /var/lib/benchweave
```

A gateway with a live run refuses typed. The refusal
(`stop_refused_run_active:`) names the run. Nothing is stopped and
nothing is recorded. The gateway keeps serving. The daemon bounds its own
connection drain, closes live SSE streams at the stop decision, and
states the armed bound in its verdict.

> **CAUTION:** THE PROTECTIVE STOP CANCELS THE LIVE RUN. WHEN THE
> COMMISSIONED WINDOW PASSES WITH NO TERMINAL RECORD, THE CLI SENDS
> SIGKILL AND THE RUN STAYS INTERRUPTED. VERIFY THE BENCH'S PHYSICAL
> STATE BEFORE YOU START NEW WORK.

`stop --protective` cancels the live run through its commissioned safe
transition. The daemon states the protective deadline in its verdict. The
CLI waits to that deadline plus a margin. Past the deadline with no
terminal record, the CLI writes its intent to the journal and sends one
audited SIGKILL. The run stays non-terminal in the store. The next
startup's recovery sweep records it `interrupted`. The CLI records no
completion that did not happen. `--protective` is a deliberate human
verb. The systemd unit's `ExecStop` stays plain (§9).

`restart` runs `stop` and then `start`. A stop refusal propagates:
nothing starts.

### The supervision file family

The lifecycle verbs keep four files beside the data directory. Each is a
sibling of `state.sqlite`:

| File | What it holds |
|---|---|
| `<data-dir>.pid` | The gateway pid, its start time, its gateway id, and its log destination. |
| `<data-dir>.stop` | The stop request, then the daemon's verdict. |
| `<data-dir>.log` | The stderr of a `start`-launched gateway. |
| `<data-dir>.supervision.jsonl` | The lifecycle journal: one JSON row per event. |

Every file in the family is mode 0600. The files carry pids, run ids,
paths, timestamps, and outcome words only. They never carry a secret or a
token.

A stop request names the launch it targets. A later gateway over the same
data directory refuses a request that names an older launch, and `start`
clears such a request before it spawns. A stale request can never stop
the next launch.

Under systemd, the unit's `ExecStop` runs the plain stop. A refusal is
visible in `systemctl status`. The manager's own ladder (SIGTERM, then
`TimeoutStopSec`, then SIGKILL) is the unattended backstop.
`TimeoutStopSec` is derived so it never cuts a commissioned transition
short (§9).

For the deployment env file, copy and fill the shipped example:

```sh
sudo cp deploy/systemd/benchweave.env.example /etc/benchweave/benchweave.env
sudo chown root:benchweave /etc/benchweave/benchweave.env
sudo chmod 0600 /etc/benchweave/benchweave.env
# edit /etc/benchweave/benchweave.env: BENCHWEAVE_SECRET=<your real secret>
```

Two files carry the name `benchweave.env`. The deployment file at
`/etc/benchweave/benchweave.env` is systemd's `EnvironmentFile` (§9).
The data-dir file at `<data-dir>/benchweave.env` is the credential file
that `serve` autoloads (§2, §3). They are different files with
different writers.

### The triage pair: `doctor` and `logs`

`doctor` checks a data directory at rest. It takes no store hold and
writes no file of its own. The read-only store probe can create the
empty SQLite `-shm` and `-wal` sidecar files, as `verify` does. Triage
therefore works while a gateway is live:

```sh
benchweave doctor --data-dir /var/lib/benchweave
benchweave doctor --data-dir /var/lib/benchweave --json
```

Each check yields one row. The row names the check, a verdict, and a
detail:

| Check | What it reports |
|---|---|
| `store` | The store opens read-only and `integrity_check` says `ok`. |
| `hold` | The store hold and its holder. A held store is not a fault; the row stays informational. |
| `pid` | The pidfile verdict: this gateway, no pidfile, a dead pid, or unknown. |
| `env_file` | The data-dir env file parses against the keys `serve` allows. The row prints key names only, never values. |
| `unit` | A service-manager unit is present at the conventional path. The row stays informational. |
| `log_destination` | The pidfile's log destination: a file, the journal, or stderr. |
| `supervision_sidecars` | The stop file and the journal beside the data directory are coherent. |

Every row ends in `pass`, `fail`, or `unknown`. The command exits 0 only
when every row is `pass`. A `fail` row or an `unknown` row exits 1. A
script that gates an action on `doctor` must not read an unverifiable
pidfile as healthy.

`doctor` is triage, not a lock. A gateway can start between a `doctor`
run and the gated action. The hold-owning commands still refuse on their
own. `doctor` adds no ownership.

`logs` tails the log destination that the pidfile names:

```sh
benchweave logs --data-dir /var/lib/benchweave
benchweave logs --data-dir /var/lib/benchweave --lines 200
```

With no pidfile, `logs` tails the `<data-dir>.log` sibling when it
exists. This is the post-mortem tail. The read is windowed. It starts at
the last 64 KiB of the file and doubles to a cap of 8 MiB. When the
requested lines cannot be served inside the window, the command refuses
typed (`logs_window_cap:`). Ask for fewer lines.

A `journal` destination runs `journalctl` for the `benchweave` unit with
fixed arguments. A host without `journalctl` refuses typed
(`logs_journal_unavailable:`). A `stderr` destination always refuses
typed (`logs_destination_stderr:`). The bytes went to a terminal this
command cannot recover.

The data-dir env file (`<data-dir>/benchweave.env`) is never a tail
source. The credential guard refuses it
(`logs_destination_credential:`). The guard compares the resolved file
identity, not the name. The guard refuses a symlink or a hardlink of
the env file under any name. A copy of the env file under a log name is
a different file, and the guard does not refuse it.

## 4. Status and the demo

`status` is polymodal. Pass exactly one of `--data-dir` and `--gateway`.
Neither flag, or both at once, refuses typed.

`--data-dir` answers the lifecycle question. It needs no token and no
live gateway. It prints the pid verdict for the data directory, the hold
state with its holder, and the log destination:

```sh
benchweave status --data-dir /var/lib/benchweave --json
```

`--gateway` speaks to a **live** gateway (observe tier or higher):

```sh
benchweave status --gateway http://127.0.0.1:8125 --token "$TOKEN"          # [interactive] on a TTY
benchweave status --gateway http://127.0.0.1:8125 --token "$TOKEN" --json
```

The `--gateway` and `--token` values can come from `BENCHWEAVE_GATEWAY`
and `BENCHWEAVE_TOKEN`.

`demo` has two modes. **Fresh-install mode** (no `--gateway`) boots an
ephemeral, `SIMULATION`-labelled simulator gateway on a scratch directory,
never your data directory. It runs the fixture procedure to a terminal
state, and tears down:

```sh
benchweave demo --fixtures /path/to/fixtures/execution --json
benchweave demo --scratch /tmp/demo --keep --fixtures /path/to/fixtures/execution   # keep the store for 'report'
```

> **Wheel installs must pass `--fixtures`.** The demo's fixture *default*
> resolves relative to the repository checkout (where the lattice lives
> beside its suites). In a wheel install that path does not exist, so the
> demo refuses with `fixture lattice not found at ...` until you pass
> `--fixtures <dir>` (or `BENCHWEAVE_FIXTURES`). The directory must carry
> `run-binding.json` — the repository's `fixtures/execution/` is the
> reference lattice. This is pinned by the clean-install test.

**Gateway mode** drives your *live* gateway instead (control tier token;
never labelled a simulation — the bench may be real hardware):

```sh
benchweave demo --gateway http://127.0.0.1:8125 --token "$TOKEN" \
    --fixtures /path/to/fixtures/execution --json
```

On a TTY both modes open a live event-fed view **[interactive]**. If you
close it early, the exit is clean. `--timeout` (default 120 s) bounds the
wait for a terminal state.

The demo refuses to compose if a live gateway already holds a store under
its scratch dir (one-coordinator rule — §11).

## 5. Report: run evidence

`report` reads the data directory **at rest** (never a live gateway;
`--gateway` is a documented not-implemented stub that refuses):

```sh
benchweave report --data-dir /tmp/demo --json
benchweave report --data-dir /var/lib/benchweave --out report.md         # markdown to a file
benchweave report --data-dir /var/lib/benchweave --bench sim-bench       # one bench
```

The report lists benches and runs (simulated ones labelled `[SIMULATION]`,
derived from the bench's stored commissioning limitation), every evidence
digest, and, honestly, any evidence whose backing bytes are gone
(`missing_evidence` is never papered over). On a TTY the report opens as a
view **[interactive]**. Like the other at-rest commands, the report takes
the store's exclusive lock for its whole read and refuses (naming the
holder) while a live gateway owns the store.

## 6. Retention: disposal projection (read-only)

`retention` reads the data directory **at rest** and projects, from a
policy file plus the store's own rows, when each capture and evidence row
becomes disposable and how fast storage grows. It is a pure
projection: **it writes nothing back**, no classification stamps, no
cached disposal dates. **It never migrates the store**, and nothing
deletes or archives anything here (`on_disposition` is a report label in
this command; the audited disposition path is the `dispose` command
below).

```sh
benchweave retention --data-dir /var/lib/benchweave --json
benchweave retention --data-dir /var/lib/benchweave --out retention.md
benchweave retention --data-dir /var/lib/benchweave --policy /etc/benchweave/retention-policy.json
benchweave retention --data-dir /var/lib/benchweave --horizon-s 604800
```

**Schema mismatches refuse (they never upgrade).** A store behind the
gateway's schema version, including a *holey* `schema_migrations` (any
applied-migration row missing, not only a lower newest version), or
written by a newer one, refuses with a `retention_store:` message naming
the mismatch. Exit code 1 applies, like every handled refusal. To project a
down-level store, open it once with a current gateway
(`setup`/`serve`/`report` upgrades it) and re-run. (`report` still shares
the old migration-on-open shape; aligning it is a follow-up, deferred in
the design record.)

> **WAL note.** Opening the store folds a crashed writer's hot
> write-ahead log into `state.sqlite` (a SQLite checkpoint on close): the
> report writes no table content (that is pinned), but the file's
> *bytes* can change. The write-back rule is logical-table, not
> byte-forensic; workflows that compare file bytes before and after a
> copy should quiesce the store first (or copy the backup command's verified
> snapshot instead).

The policy file defaults to `<data-dir>/retention-policy.json`; absent
there, every row reports `ungoverned`. A policy file that is present but
invalid refuses, as does an explicitly passed `--policy` that is missing.
The document is validated gateway-side: `duration_s` (integer seconds ≥
1, bounded by the datetime domain ceiling 253402300799), `retain_after`
(`landing` or `run_end`; `last_access` refuses until the store durably
tracks access times), `on_disposition` (`delete`/`archive`/`review`),
`hold: true` (no disposal date), and data-class selectors
`capture:<format>` / `evidence:<kind>` (dots and uppercase admitted —
any class the report can name is governable; the capture lane stays a
closed vocabulary). Resolution: bench class → bench default → global
class → global default — and every row names the **winning** entry
(`matched_selector`, `matched_scope`, `matched_rule`), never a shadowed
rule.

Each disposal row carries its status: `scheduled` (with the computed
`disposal_date`), `held` (no date: the rule keeps the row), `ungoverned`
(no policy matched), or `anchor_unresolved` (no resolvable offset-bearing
anchor: a missing terminal record, a naive or unparseable stamp). The
count of `anchor_unresolved` rows is disclosed. `run_end` anchors on the
run's terminal record `ended_at` (immutable), never the run-state
projection stamp.

The report discloses its own arithmetic, per lane with its basis and
denominator: stored bytes are `SUM(LENGTH(data))` over the artifact table
(content-addressed dedup under-counts); the growth lanes sum **per-row**
artifact lengths / charged bytes (shared artifacts over-count per row);
and the quota wedge forecasts the capture writer's **reservation ledger**
(staged reserved + finalised charged — the figure G3 enforces; the ledger
is not monotone: finalise re-prices and the abort sweep refunds).

**Growth projection.** Per stream and key the wire carries
`observed_bytes`, `observed_span_s`, `n`, `rate_Bps` and
`projected_horizon_bytes`. The rate is extrapolated over one
operator-chosen horizon (`--horizon-s`, default 2592000 s / 30 days,
accepted range 1..253402300799, the datetime-domain ceiling, the same
bound `duration_s` carries). The value is the same for every row, so
projections are comparable. Unestimable streams (single event, zero
span, naive or unparseable stamps) render absence: excluded, counted and
disclosed, never a zero projection. Held classes (every governing rule
is `hold: true`) project the same horizon growth, labelled `held` (they
never empty at disposal time).

**Quota wedge.** Per capture context (per run), used bytes from the
writer's ledger and the time to exhaust `--max-dataset-bytes` (or
`BENCHWEAVE_MAX_DATASET_BYTES` — both knobs validate identically: an
integer ≥ 1, or a typed refusal). States: `forecast` (exhaustion at a
date), `at_ceiling` (G3 refuses new captures now), `over_ceiling`
("over ceiling by N bytes" — never a negative forecast), `zero_growth`
("measured zero growth", n/span shown), `unestimable_rate` (no rate —
never a clean 0), `ceiling_unknown` ("ceiling unknown; projection
omitted"). A forecast whose exhaustion instant falls beyond the datetime
domain keeps `time_to_exhaustion_s` (the honest figure) and renders the
instant absent, disclosed — it never kills other rows' output. A closed
run's row is labeled `run closed` and carries no
exhaustion forecast. Hold-heavy exhaustion hard-blocks new captures — that wedge is
disclosed in the report, and the remediation is now the audited path:
`benchweave dispose --execute` (next section) reclaims overdue
delete-tier rows under the store hold. Review-tier rows remain blocked
there; archive-tier rows move offline when dispose runs with
`--archive-target` (verified content-addressed copies; the store copy is
reclaimed); otherwise raise the ceiling.

Under `--bench`, rows whose run exists on another bench filter out;
unattributed keys (including `run:` keys whose run has no run row)
always stay and are disclosed by count. Like the other at-rest commands,
`retention` takes the store's exclusive lock for its whole read and
refuses (naming the holder) while a live gateway owns the store.

## 7. Dispose: audited delete-tier disposition

`dispose` is the audited path the retention wedge disclosure points at:
it deletes overdue **delete-tier** rows (finalised captures and evidence
rows whose governing policy rule says `on_disposition: delete` and whose
disposal date has passed) **through a complete audit trail** — the plan,
the audit record and the deletion commit in ONE transaction, so a
committed deletion without its audit row cannot happen.

```sh
benchweave dispose --data-dir /var/lib/benchweave                 # dry run (default): writes nothing
benchweave dispose --data-dir /var/lib/benchweave --execute       # dispose through the audit trail
benchweave dispose --data-dir /var/lib/benchweave --policy /etc/benchweave/retention-policy.json --execute
benchweave dispose --data-dir /var/lib/benchweave --bench sim-bench --execute
benchweave dispose --data-dir /var/lib/benchweave --execute --archive-target /mnt/offline/benchweave
benchweave dispose --data-dir /var/lib/benchweave --verify-archive --archive-target /mnt/offline/benchweave
```

> **CAUTION:** DELETE IS IRREVERSIBLE. THE AUDIT ROW RETAINS THE DELETED
> CONTENT'S DIGEST AND BYTE LENGTH, NEVER THE BYTES. ARCHIVAL IS THE
> RECOVERABLE TIER.

**Dry run by default; `--execute` to act.** Without the flag the command
projects the plan (per-row outcome, counts, bytes that would be
reclaimed) and writes nothing — every table stays byte-identical. With
`--execute` the whole invocation commits as one transaction: the
invocation row, one audit row per disposed row (its full decision
envelope content-addressed as an artifact, digest pinned in the row),
the guarded exact-row deletions, and artifact garbage collection that
counts live references only.

**A policy is required.** Disposition never runs ungoverned: with no
policy file at the default location and no `--policy`, the command
refuses typed. Review-tier rows are **blocked** (moving a row out of
review is a policy edit); archive-tier rows execute only with
`--archive-target` — without one they are **blocked and never deleted**
(the output names the missing flag), and the delete-tier rows in the
same invocation still execute. Blocked counts are in the output.

**Never migrates the store.** Like `retention`, a schema mismatch (a
store behind the gateway, holey, or newer) refuses with a
`retention_store:` message naming the mismatch and the upgrade path
(open it once with a current gateway, then retry). A missing v6
disposition-table store refuses the same way.

**Delete is irreversible.** Each audit row retains the deleted
content's digest and byte length (`deleted_artifact_id` /
`deleted_byte_length`), never the bytes — delete reclaims space (the
capture ledger and the G3 allowance recover immediately); it is not a
backup. Archival is the recoverable tier (below). The audit trail
itself (`dispositions` / `disposition_invocations`) is history, never
deleted, and is not governed by the policy it audits.

### The archive tier (`--archive-target`)

`on_disposition: archive` rows become executable when you name an
offline destination directory:

```
<target>/
  objects/<artifact_id>            # the preserved bytes, named by content
                                   #   address (art-<sha256>) — the same id
                                   #   as the in-store artifact had
  manifests/<invocation_id>.json   # canonical JSON: invocation id, actor,
                                   #   policy digest, written_at, resolved
                                   #   destination, objects + lengths, counts
```

**Copy-verify-commit ordering (the crash story).** The offline
filesystem is outside the SQLite transaction, so ordering — not
atomicity — is what makes the move honest. Every distinct archived
object is staged and re-verified at the destination BEFORE the store
transaction opens: temp file → fsync → atomic `os.replace` → re-read
from the destination → re-hash against the content address (a power
loss after COMMIT cannot leave the trail referencing bytes that never
reached the destination platter). A crash may therefore leave the
destination holding MORE bytes than the committed trail references —
**over-preserved, never under-preserved**. Objects whose invocation
never committed are content-addressed and verify-and-skip on re-run;
`--verify-archive` reports the leftovers as orphans. Staging is
STREAMING: objects are placed one payload at a time and every hash
runs in 1 MiB blocks, so the invocation's peak memory is bounded at
one artifact's payload plus block overhead — it does not scale with
the number or total size of archived objects (pinned by a tracemalloc
ceiling over a two-8-MiB-artifact archive).

**Mixed invocations are one transaction.** A plan with both tiers
executes in the ONE transaction: a crash or refusal disposes nothing of
either tier. Re-runs are idempotent (content-addressed objects
verify-and-skip; committed rows cannot be re-selected). A re-run that
selects nothing stages nothing and writes NO manifest — manifests ride
the staging pass and describe the objects it placed; the store's
invocation row is the no-op's record.

**The manifest has no consumer in the tooling.** It is an operator-facing
index: the committed trail row is the commitment record and the
machine-read authority (`--verify-archive` reads the trail, never the
manifest). The asymmetry worth naming: under TOTAL store loss the
manifests are the only surviving index of what was archived — the trail
they summarize is gone with the store — yet nothing in the tooling
consumes them today. Treat them as durable operator documentation, not
as verification input.

**`archive_verified_at` is the plan instant.** It is the caller-supplied
`now` of the invocation (STO-1) — one instant for the whole invocation —
and the destination objects are fsynced and re-read around it, so an
object's file mtime can land before OR after the recorded instant.
mtime-vs-`archive_verified_at` is therefore NOT a valid forensic
ordering signal; the trail's proof is the content address, not
timestamp comparisons.

**Typed refusals** (the `archive_target:` family): an unwritable or
uncreatable target; a target resolving inside the data dir (refused:
`restore` swaps the whole data directory, and an archive inside it
would be destroyed by disaster recovery); a pre-existing destination
object whose bytes do not hash to its content address (never silently
overwritten: overwriting would launder destination corruption into a
fresh "verified" copy).

**The audit columns, record vs reference.** An archived row's audit
envelope carries `archived_artifact_id`, `archived_byte_length`,
`archive_destination`, `archive_verified_at` (the instant the
destination re-read matched — the plan instant, one per invocation);
`deleted_artifact_id` stays NULL and `deleted_byte_length` 0 (nothing
was destroyed). `archived_artifact_id` is a RECORD, never a live
reference — the same grammar as `deleted_artifact_id`: counting it in
the artifact GC would keep every archived artifact in the store forever
and defeat the move. Once no live row references it, the in-store copy
is collected; the offline object is the survivor, and the trail row
plus its decision artifact stay in the store as the finder's index. An
artifact shared with a retained row survives in-store AND exists
offline (sharing is a store concept; the object is the content).
Archived captures relieve the G3 ledger exactly like deleted ones.

**What "archived" does NOT prove: destination health.** The trail
proves the copy was byte-identical at `archive_verified_at`; the medium
can rot or be deleted afterwards. `--verify-archive` re-proves every
archived row's object (present, re-hashed, length matched) and names
drift per object (`absent` / `digest_mismatch` / `length_mismatch`,
exit 1 on any drift); orphans are reported, never deleted. **Verify
reads each row's recorded `archive_destination`**; that column is what
it exists for, so archiving later batches to a second target never
makes earlier rows read as drift. The `--archive-target` flag is only a
fallback for rows that lack a recorded destination (it stays the
store/dispose-time argument). Relocating a destination directory
therefore reads as `absent` at the recorded path: the trail names where
the copy was verified, not where bytes may have been moved since.
Restoring archived bytes back into a store is deferred (design record
D1 — first operator request); the verify arm is its trust basis.

**Ledger relief, in two named units.** Disposing finalised captures
drops their charged bytes from the per-context reservation ledger
(`charged_ledger_bytes`, the figure G3 enforces), so an at/over-ceiling
context recovers headroom exactly when its delete-tier rows go. What the
artifact GC physically removes from disk is reported separately as
`artifact_bytes_freed`: evidence rows sharing one artifact make a plain
row-bytes sum double-count and diverge from physical disk, so the two
units are never summed across meanings (the row-bytes figure is kept as
`bytes_reclaimed`, labelled as the projection sum).

**Bench scope is inherited from the report.** Under `--bench`, rows whose
run exists on another bench are excluded — but unattributed keys and
non-run-prefixed context keys stay in scope by the report's
never-vanish rule. A bench filter is therefore not a containment
boundary for keys that never mapped to a bench; scope your policy
selectors if you need finer containment.

Like the other at-rest commands, `dispose` takes the store's exclusive
lock for its whole run (a maintenance window: stop the gateway first)
and refuses, naming the holder, while a live coordinator owns the store.
Scheduling is operator-side (cron/systemd); the command is the bounded,
operator-invoked unit.

## 8. Backup and restore

```sh
benchweave backup --data-dir /var/lib/benchweave --out /var/backups/benchweave
benchweave verify  --data-dir /var/backups/benchweave/backup-<iso>     # any archive verifies
benchweave restore --archive /var/backups/benchweave/backup-<iso> --data-dir /var/lib/benchweave
benchweave verify  --data-dir /var/lib/benchweave                        # exit 0 iff clean
```

A backup is `backup-<iso>/` holding a self-contained SQLite snapshot
(`sqlite3` backup API; committed WAL frames folded in), a verbatim copy
of `content/`, and `manifest.json` with the sha256 of every file.
`restore` re-verifies **every** manifest digest, refuses any staged file
the manifest does not list (a backup tree is complete; extras are
tampering), and runs a SQLite integrity check on a staged copy *before*
anything in the data directory is touched, then swaps it in. The
previous directory is kept beside it as `<name>.pre-restore-<iso>`.

Both mutating commands refuse (naming the holder) while a live gateway
holds the store. Stop the gateway first (§11).

> **CAUTION:** A BACKUP DOES NOT COPY THE CREDENTIAL FILE, AND A RESTORE
> DOES NOT WRITE IT. `benchweave.env` IS DELIBERATELY NOT BACKED UP: A
> BACKUP COVERS *STATE + CONTENT* ONLY. AFTER A RESTORE (ESPECIALLY ONTO
> A REBUILT MACHINE) RE-CREATE OR RE-PLACE YOUR CREDENTIAL FILE YOURSELF.
> IF YOU HAND-ADDED SERVICE KEYS TO IT (QUOTA CEILINGS,
> `BENCHWEAVE_ENV`), PLACE THEM AGAIN AFTER THE RESTORE. WITHOUT THE
> QUOTA KEYS, ADAPTER-BRIDGE RUNS REFUSE (§3). WITHOUT `BENCHWEAVE_ENV`,
> THE GATEWAY STARTS IN DEVELOPMENT POSTURE WITHOUT A WARNING.
> `benchweave setup` on a fresh dir generates one; keep your existing
> secret safe and separate from the backup location. A restored gateway
> re-uses the operator's kept credential.

## 9. systemd deployment

The shipped unit template is `deploy/systemd/benchweave.service.template`:
the **nine hardening directives** from `deploy/PERMISSIONS-REVIEW.md` §3
(`Type=simple`, a dedicated `benchweave` user, `NoNewPrivileges`,
`ProtectSystem=strict` with a single `ReadWritePaths` data dir,
`PrivateTmp`, an empty `CapabilityBoundingSet`, `MemoryDenyWriteExecute`,
`EnvironmentFile`) plus additional §4 sandboxing, `Restart=on-failure`, a
plain `ExecStop` (`benchweave stop`), and a derived `TimeoutStopSec`.
Render it with the service verb (issue #422):

```sh
sudo benchweave service install --data-dir /var/lib/benchweave
sudo systemctl daemon-reload
sudo systemctl enable --now benchweave
journalctl -u benchweave -f
```

`service install` renders from the store at rest. It refuses while a
gateway holds the store, because install-time is stopped-time. It refuses
a data directory with no store. It derives `TimeoutStopSec` from the
commissioned protective ceilings: the largest commissioned
`safe_transition.max_duration_ms`, plus 30 s. A store with no commissioned
ceiling renders the systemd manager default instead, with a comment that
names the reason. On macOS, the same command also renders the launchd
plist analogue (`~/Library/LaunchDaemons/com.benchweave.gateway.plist`).
Pass `--unit-output` or `--plist-output` to render to a file you choose.

To render by hand, substitute all three placeholders:

```sh
sed -e 's|{{DATA_DIR}}|/var/lib/benchweave|g' \
    -e 's|{{ENV_FILE}}|/etc/benchweave/benchweave.env|g' \
    -e 's|{{TIMEOUT_STOP_SEC}}|90s|g' \
    deploy/systemd/benchweave.service.template | sudo tee /etc/systemd/system/benchweave.service
```

The `90s` value is the manager-default arm that CI rehearses. The honest
value for your store comes from `service install`. Under systemd, an
`ExecStop` refusal (a live run) surfaces in `systemctl status`.
`TimeoutStopSec` then bounds the manager's SIGTERM-to-SIGKILL ladder as
the unattended backstop.

Preconditions the rendered unit assumes (and CI rehearses):
`useradd --system benchweave`, `/var/lib/benchweave/` (the one writable
root), and the filled `/etc/benchweave/benchweave.env`.

systemd injects the unit's `EnvironmentFile` into the process
environment before Python starts. An explicit process environment always
wins (§3), so the unit file keeps its priority. When the unit file omits
`BENCHWEAVE_SECRET`, the data-dir env file supplies it.

Every directive's threat rationale lives in
**`deploy/PERMISSIONS-REVIEW.md`** — read it before changing the unit.

**Outbound plugin traffic.** The unit does not bound the outbound
connections that a plugin makes. It fences address families only. A plugin
runs in-process with the authority of the gateway. It can connect to any
address that the permitted families let it reach. This is an accepted risk
until the lane can name the legitimate endpoints of a plugin. The operator
deploy configuration owns the address allowlist when it comes. Read
`deploy/PERMISSIONS-REVIEW.md` §8 before you commission a plugin from a
publisher that you do not control. Read the capability declaration of the
plugin in the catalogue. A declaration of network egress is not a limit.

> **macOS boundary.** Development happens on macOS, where neither systemd
> nor `systemd-analyze` exists. The unit's *syntax* gate is CI: the
> `systemd` job in `.github/workflows/ci.yml` renders the template and
> runs `systemd-analyze verify` on ubuntu-latest (plus a pytest assertion
> that no `{{...}}` placeholder survives rendering). Local macOS checks
> cover rendering only; behavioural verification of the unit happens on
> Linux.

## 10. Command reference

Nineteen commands — `benchweave --help` is the full surface:

| Command | One-liner | Key flags |
|---|---|---|
| `setup` | Initialize an at-rest data directory | `--data-dir` (req), `--show-secret`, `--json` |
| `serve` | Run the gateway (foreground; autoloads the data-dir env file) | `--data-dir`, `--host`, `--port` |
| `start` | Run the gateway in the background (stderr to `<dir>.log`) | `--data-dir` (req), `--host`, `--port` |
| `stop` | Stop the gateway (plain: an active run refuses typed; `--protective` cancels through the safe transition) | `--data-dir` (req), `--protective`, `--json` |
| `restart` | Stop then start; a stop refusal propagates | `--data-dir` (req), `--host`, `--port` |
| `status` | Polymodal: the live REST view, or the lifecycle verdicts | `--gateway` + `--token`, or `--data-dir` (exactly one mode), `--json` |
| `service` | Render the service-manager files (`install`) | `install --data-dir` (req), `--unit-output`, `--plist-output` |
| `doctor` | Read-only triage over the data directory: seven check rows, exit 0 only when every row passes (an `unknown` row also exits 1); triage, not a lock; a gateway can start between the check and a gated action | `--data-dir` (req), `--json` |
| `logs` | Tail the named log destination (a file, or the journal via `journalctl`; the post-mortem `<dir>.log` when no pidfile; the env file is refused as a destination) | `--data-dir` (req), `--lines` (default 50), `--json` |
| `token` | Mint an operator bearer token from the data directory's signing secret (the secret stays on disk and is never printed) | `--data-dir` (req), `--scope` (repeatable), `--ttl-mins`, `--json` |
| `ui-login` | Mint a one-use browser login URL (the URL expires in 60 s; the session is at most as wide as the token) | `--gateway-url` (req), `--token` (req), `--scope` (repeatable), `--ttl-mins`, `--json` |
| `demo` | Built-in simulator demonstration | `--gateway`/`--token`, `--scratch`, `--keep`, `--timeout`, `--fixtures`, `--json` |
| `report` | Run evidence from the store at rest | `--data-dir` (req), `--bench`, `--out`, `--json` |
| `retention` | Disposal/growth projection (read-only; never migrates the store) | `--data-dir` (req), `--bench`, `--policy`, `--max-dataset-bytes`, `--horizon-s`, `--out`, `--json` |
| `dispose` | Audited disposition (delete tier; archive tier with `--archive-target`; dry run by default; never migrates the store) | `--data-dir` (req), `--bench`, `--policy`, `--execute`, `--archive-target`, `--verify-archive`, `--out`, `--json` |
| `backup` | Verified snapshot of store + content | `--data-dir` (req), `--out`, `--json` |
| `restore` | Verify an archive and swap it in | `--archive` (req), `--data-dir` (req), `--json` |
| `verify` | Manifest digests + store integrity | `--data-dir` (req), `--json` |
| `evidence` | Generate/index the retained evidence tree (`runs`/`timing`/`faults`/`index`) | `--dest` (req), `--count`, `--seed`, `--timeout`, `--fixtures`, `--json` |

The standards family is a separate argparse tree rather than a `benchweave`
subcommand — `python -m benchweave.standards --help` is its authority (the
operator-facing commands above are the shipped binary; these manage the
vendored standards corpus a checkout carries):

| Subcommand | One-liner |
|---|---|
| `export` | Write the SDK-facing bundle |
| `check` | Verify the pinned SDK against a fresh export |
| `matrix` | Write or verify `docs/compatibility-matrix.md` |
| `versions` | Print main, standard, SDK lock and submodule versions |
| `repin` | Recompute corpus-manifest sha256 rows from the on-disk corpus |
| `list` | Print per-standard range, retained/carried/served sets, yanks, retirements |
| `pin` | Resolve a package's constraints into its `contracts/lock.json` |
| `upgrade` | Move exactly one standard's lock row to a precise version |
| `why` | Explain the current resolution: per standard, the rung that fired |

Exit codes: 0 on success; 1 on any handled refusal (bad usage, unreachable
gateway, rejected token, failed verify, a `doctor` row that is not
`pass`); 130 on Ctrl-C.

## 11. Troubleshooting

**A mutating command refuses, naming a holder** — e.g.
`refusing: a live gateway holds /var/lib/benchweave/state.sqlite` or
`store held by gateway gw-...`. One coordinator owns a store at a time:
stop the serving gateway (`sudo systemctl stop benchweave`) before
`backup`, `restore`, or pointing the demo's scratch at a held tree. The OS
releases the hold if the process died; a wedged gate self-clears on
process death. `benchweave stop --data-dir ...` (§3) is the verb for an
unsupervised gateway.

**`stop_refused_run_active: ...`** — the gateway has a live run, so the
plain `stop` refused. Nothing was stopped and nothing was recorded. Wait
for the run to end and stop again. To cancel the run now, use
`benchweave stop --protective` (§3) and read its caution first.

**`stop_timeout: ...`** — the daemon did not answer the stop request
within 15 s, or accepted it but did not exit in its stated window. Read
`<data-dir>.log` and `benchweave status --data-dir ...` before you act
again. A dead launch's stale sidecar files clear on the next `stop` or
`start`.

**`supervision_stale_pid:`, `supervision_pid_unknown:`, or
`supervision_hold_desync:`** — the pidfile beside the data directory does
not agree with the live process or the store hold. Nothing was signaled.
Run `benchweave status --data-dir ...` and find which process owns the
bench before you act.

**`service_install_refused_store_held: ...`** — install-time is
stopped-time: a live gateway holds the store. Stop the gateway first
(§3), then render the unit again.

**`startup_admission_rejected: ...` / `Application startup failed`** —
the fixture lattice failed the startup admission gate: a document is
schema-invalid (`schema:`), a digest pin disagrees with the bytes it
names (`digest_mismatch:`), a required pin or descriptor is missing
(`pin_absent:`), or a pinned file is absent from the lattice (a
`FileNotFoundError` naming the device and digest prefix). The gateway
refuses to boot and writes nothing to the store — the empty inventory is
by design, not data loss. Fix the lattice so every pinned document
agrees byte-for-byte with its pins and restart. The same damaged lattice
also logs `recovery_skipped` on any gateway that did boot before the
gate was wired; after repair those runs recover on the next restart.

**`fixture lattice not found at ...`** — the demo (or a gateway in
fresh-install posture) could not resolve the fixture lattice. Pass
`--fixtures <dir>` pointing at a directory carrying `run-binding.json`
(the repository's `fixtures/execution/`), or set `BENCHWEAVE_FIXTURES`.
Wheel installs have no repository default — the flag is required there.
The same variable feeds `serve`.

**`refusing to boot: BENCHWEAVE_ENV=production with an unusable
BENCHWEAVE_SECRET ...`** — production posture refuses an unset, empty, or
publicly-known secret (including the deploy example's placeholder). Set a
real secret in the env file (`openssl rand -hex 32`) and keep the file 0600.

**`missing required environment variable 'BENCHWEAVE_DB'`** — `serve`
has no store locator. Pass `--data-dir`, set `BENCHWEAVE_DATA_DIR`, or
export `BENCHWEAVE_DB` (plus the other variables your deployment
configures, §3).

**`env_file: ...`** — the data-dir env file refused to load (§3). The
message names the path, the line, and the problem. It never shows the
value. Correct the named line. The file carries allowlisted service
keys only.

**`not_ready` registry posture** — on boot, stderr may say
`no fixture registry root — the registry admin change kinds stay not_ready
(fail-closed)`. The gateway runs, but the two registry change kinds are
unavailable: no `fixtures/registry/keys/main.pub.pem` trust root was found
(default resolved from the repository; wheel deployments point
`BENCHWEAVE_REGISTRY_DIR` at a copied registry root). This is the
documented fail-closed posture, not a crash.

**`run_quota_config_absent: ...`** — a run on an adapter bench (a device
whose declared generation carries an activation record) tried to construct
bridges without the required operator ceilings. Set
`BENCHWEAVE_MAX_DATASET_BYTES` and `BENCHWEAVE_MAX_EVENT_BATCH` in the
gateway's environment and restart. Benches without commissioned adapter
closures never hit this refusal.

**`run_device_declarative_fallback: ...`** — an adapter-mode descriptor
with no commissioned closure for its declared generation ran the committed
simulator plugin instead of a bridge. If this is unexpected, the bench's
device `generation` and the gateway's activation records
(`<data-dir>/registry/activations/<bench>/activation-<n>.json`) drifted
apart. Check which generation the admin act actually activated.

**`archive ... has no manifest.json` / digest mismatches on restore** —
the target is not a `backup-<iso>/` directory, or its contents changed
after the backup. A damaged archive *must* refuse; take a fresh backup.

**Demo timing out** — `run <id> did not reach a terminal state within
120.0s (last state: ...)`: raise `--timeout`, or check the gateway's own
logs in gateway mode.

**`refusing to boot: the registry trust root was refused (...)`** —
`BENCHWEAVE_TRUST_VERIFIER` is set, and the gateway did not trust the key
at the registry's keys path. The reason is in the brackets. The gateway
does not open its store. See §12 for each reason and what to do.

## 12. Trust-root provisioning and the production posture

The gateway verifies each registry signature against one trust root for
each origin. The trust root is the public key at `keys/main.pub.pem` in the
registry directory. This section tells you how the gateway decides to trust
that key.

### The default posture

`BENCHWEAVE_TRUST_VERIFIER` is not set. The gateway loads the key at the
keys path with no check. This is the posture before the trust cutover. It
is also the posture for development. Use this posture only when you control
the registry directory. Keep a development registry root local and
disposable.

### Why a trust policy is necessary

A person who can write to the registry directory can replace the key at the
keys path. The gateway then trusts a key that the registry does not
control. Every registry signature then agrees with that key. The trust
policy stops this. The gateway trusts the key only when a signed list
confirms its fingerprint. The gateway verifies the list with a key that you
provision outside the registry directory.

### What the gateway reads

The gateway reads three things when it starts:

| Thing | Where | Who provides it |
| --- | --- | --- |
| The trust root | `<registry>/keys/main.pub.pem` | The registry |
| The fingerprint list | `<registry>/trust-roots.json` and `trust-roots.sig` | The registry |
| The verifier key | The file that `BENCHWEAVE_TRUST_VERIFIER` names | You |

The fingerprint list is one JSON object with three keys: `metadata_type`,
`sequence`, and `keys`. `metadata_type` is always `benchweave.trust-roots`.
`sequence` is a whole number that increases with each change. `keys` is a
list of entries. Each entry has exactly these four fields:

```json
{
  "subject": "origin-main",
  "role": "origin",
  "fingerprint": "<64 lowercase hexadecimal characters>",
  "lifecycle": "active"
}
```

`subject` is the registry id of the origin. `role` is `origin` or
`publisher`. `lifecycle` is `active`, `retired`, or `revoked`. The
fingerprint of a key is the SHA-256 digest of its DER SubjectPublicKeyInfo,
in lowercase hexadecimal. `trust-roots.sig` holds the Ed25519 signature over
the exact bytes of `trust-roots.json`.

### Arm the trust policy

1. Provision the verifier. Copy the public key of the trust-metadata
   verifier to the gateway host. Put it outside the registry directory and
   outside the data directory, for example in `/etc/benchweave/`. Permit
   only root to write the file. Permit the service to read it. The private
   half of this key stays with the registry operator. It does not go on the
   gateway host.
2. Make sure that the registry publishes the fingerprint list. The list
   must name the fingerprint of the key at the keys path with the lifecycle
   `active`.
3. Set `BENCHWEAVE_TRUST_VERIFIER` to the path of the verifier file.
4. Set `BENCHWEAVE_TRUST_MINIMUM_SEQUENCE` to the sequence of the list. This
   records the cutover. The gateway then refuses each list that has a lower
   sequence.
5. Restart the gateway.

The gateway refuses to start when it does not trust the key. It shows a
message that starts with `refusing to boot: the registry trust root was
refused`. It does not open its store. systemd then tries to start the
service again after a delay. Each start refuses again. Correct the cause.

### What each refusal means

| Reason | Meaning | What to do |
| --- | --- | --- |
| `trust_metadata_absent` | The registry does not publish `trust-roots.json`. | Publish the list, or unset `BENCHWEAVE_TRUST_VERIFIER`. |
| `trust_metadata_signature_invalid` | The list is missing its signature, or the verifier did not sign the list. | Make sure that the registry signed the list with the key that matches your verifier. |
| `trust_verifier_invalid` | The verifier file is not an Ed25519 public key. | Provision the correct public key. |
| `trust_metadata_invalid` | The list has a field or a value that the gateway does not permit. | Correct the list. |
| `trust_metadata_stale_sequence` | The list is older than the recorded cutover, or older than a list that this gateway read before. | Publish a current list. Do not decrease `BENCHWEAVE_TRUST_MINIMUM_SEQUENCE`. |
| `trust_floor_invalid` | The file `trust-metadata-floor.json` in the data directory is not valid. | Examine the file. A person or a program changed it. |
| `trust_floor_unwritable` | The gateway cannot write the file `trust-metadata-floor.json` in the data directory. | Make the data directory writable for the service user. |
| `trust_root_invalid` | The key at the keys path is not an Ed25519 public key. | Install a valid key. |
| `trust_root_unlisted` | The list does not name the fingerprint of the key at the keys path. | Install the key that the list names, or publish a list that names the installed key. |
| `trust_root_ambiguous` | The list names two active keys for the origin. | Publish a list with one active key for the origin. |
| `trust_root_inactive` | The list names the key, but the key is retired or revoked. | Install the active key that the list names. |

### Rotate or revoke a key

The registry publishes a new list with a higher sequence. The lifecycle of
the old key changes to `retired` or `revoked`. The lifecycle of the new key
is `active`. A release that only the old key signed then fails verification.
It is not necessary to change or to withdraw each release. The gateway
reads the list when it starts. A new list has an effect at the next start.

### The local sequence floor

The gateway records the highest sequence that it read. The record is the
file `trust-metadata-floor.json` in the registry work directory inside the
data directory. The record prevents an old list from making a retired key
trusted again after a restart. A person who can write to the data directory
can decrease this record. `BENCHWEAVE_TRUST_MINIMUM_SEQUENCE` prevents this.
It is in the environment of the service, thus a person who can write to the
data directory cannot decrease it. Increase this value when you record a new
cutover.

### The production posture

`BENCHWEAVE_ENV=production` does two things. It arms the secret posture in
§9. It also puts the registry session of the gateway in the production
posture. A gateway in the production posture refuses an unsigned
development origin. An unsigned development origin does not verify
signatures. Without `BENCHWEAVE_ENV=production` the gateway is in the
development posture. The development posture permits development origins.
This is the posture for development and for tests. See the device developer
guide for the local development procedure.

### What is not built yet

The registry repository does not publish a fingerprint list at this
revision. A tool to produce the list is not shipped. Do not set
`BENCHWEAVE_TRUST_VERIFIER` until the registry publishes the list. The
format in this section is the format that the gateway reads. The registry
repository must agree to this format before the cutover.
