# UI authentication

An operator mints a bearer token from the data directory's signing secret,
exchanges a one-use login code for a browser session, and the session ends
at logout, expiry or gateway restart. The browser never holds the token.

## Sub-features

- `token` — mint an operator bearer token (observe/control/admin scopes).
- `ui-login` — mint the one-use login URL (60 s expiry, single use).
- `login-exchange` — the 303 to a code-free `/ui/` with the session cookie.
- `session` — server-side record; cookie is an opaque id only.
- `logout` — server-side deletion (route exists, CSRF-enforced; NO page
  control renders it at this revision — see Gotchas).
- `refusals` — unknown/expired/used codes render identically; scope-refused
  pages show refusal rows.

## How to get to it (user POV)

- `benchweave token --data-dir <dir> [--scope stg:…] [--ttl-mins N]`.
- `benchweave ui-login --gateway-url <url> --token <token>`.
- The browser: open the printed URL once, within 60 s.

## Driving it with the gateway harness

Preconditions: launched run; browser harness available.

- Mint tokens OUTSIDE capture (their stdout IS the credential):
  `TOKEN=$(uv run --no-sync benchweave token --data-dir "$data_dir")` —
  then `export BW_VERIFY_REDACT="$TOKEN"` before any recorded step. A
  control-tier twin: `--scope stg:control`.
- Login URL outside capture:
  `LOGIN_URL=$(uv run --no-sync benchweave ui-login --gateway-url
  "$base_url" --token "$TOKEN")`; grep the run dir afterwards to prove no
  evidence file contains it (`grep -R "$LOGIN_URL" "$run_dir"` finds
  nothing). It expires in 60 s — use it immediately.
- Exchange: navigate the browser to `$LOGIN_URL` → HTTP 303 to `/ui/`,
  cookie `bw_session` set (httpOnly, SameSite=Strict, path=/ui), URL bar
  code-free, `[data-bw-bench-list]` renders. Screenshot into `logs/`.
- Identity strip: `[data-bw-gateway-id]` equals `manifest.json`'s
  `gateway_id`; `[data-bw-scopes]` shows the session's scopes.
- One-use proof: navigate to `$LOGIN_URL` a SECOND time → the
  unauthenticated refusal page (identical for unknown/expired/used codes).
- Refusal shape: `[data-bw-refusal-code]` with value `unauthenticated` and
  its `[data-bw-refusal-what]` text (the refusal BLOCK; there is no
  `[data-bw-correlation-id]` — nothing reached the operations layer).
  `[data-bw-failure]` is the separate operation-failure page shape, not
  this one.
- Gateway restart ends every session (GW-94): drive
  `helpers/restart.sh "$run_dir"` (lifecycle.md), then navigate `/ui/`
  with the still-held cookie → the unauthenticated refusal page.

## Gotchas

- KNOWN PROBLEM (undrivable at this revision): NO page renders a logout
  control — no template posts to `/ui/logout` (the POST route exists and
  is CSRF-enforced). Server-side logout is therefore not drivable as a
  user step; the session-end proofs that ARE drivable are expiry and the
  restart kill (GW-94) above. Record this as a known problem, never as a
  pass.
- The login URL is a credential: single use, 60 s, and NEVER through
  `step.sh` or any echoed capture — the #85 evidence rule.
- `ui-login` with `--ttl-mins` beyond the token's own expiry is refused
  (narrowing only, never clamped); mint a longer-lived token instead.
- An observe-tier token is the default and reaches every READ page; drives
  of controls/changes/demo need `stg:control` (see controls.md, demo-run.md).
- Sessions die on restart — re-mint and re-login after any `restart` step.
