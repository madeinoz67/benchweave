"""WP07 Task 10 parity suite: REST and MCP are the same instrument, per-op.

One live gateway (real store/content/bootstrap/app/worker via ``create_app``,
uvicorn on a real loopback port — Task 8's pattern; REST rides the same port's
``/v1`` routes) serves BOTH transports. Every shared operation is fired with
the same logical request on each transport and the FULL contract envelope is
compared: MCP ``structuredContent`` must equal the REST body field-for-field
(the adapters wrap the one seam in the one envelope), and each reachable
failure class must surface the same error code at REST's
``error_http_status`` and inside the MCP envelope.

Deviation register — what this suite PINS as documented deviations (each has
a test; none is silent) versus what it proves equal:

- D1 ``run_get`` tier (catalog is authority): the seam required ``control``
  while the catalog declares ``observe``. The seam was FIXED to observe; the
  suite pins both tiers (observe passes directly, control passes via the
  observe ⊆ control ⊆ admin hierarchy).
- D2 ``change_apply`` body — CLOSED (WP08 Task 6, interface/0.1.0 errata):
  the 1.1.0 catalog's REST input schema did not declare ``approver_token``,
  but the REST adapter forwarded it as a seam kwarg (Task 9 disclosure).
  The amendment ships as the versioned corpus revision
  ``contracts/interface/0.1.0/`` (vendored from ``docs/interface/0.1.0/``;
  1.1.0 bytes untouched); the seam now validates the token-bearing body
  the adapter actually sends, and this suite pins it end-to-end
  (authenticated apply over REST succeeds; apply without the detached token
  fails closed ``forbidden``/``missing_token``). The three admin ops are
  REST-only by catalog: no MCP twin exists.
- D3 required-vs-defaulted params — CLOSED (WP08 Task 1, as a side effect
  of D8 seam validation): catalog input schemas declare paging/chunk
  params REQUIRED; REST rejects an absent param as 400 ``invalid_request``.
  fastmcp 4.0.3 does not enforce the pinned schema's ``required`` at
  dispatch, so the MCP tool signatures' dummy defaults still fire — but the
  seam now validates the defaulted payload: every empty-string default
  (``run_id``/``bench_id``/``reason``/...) violates the corpus pattern or
  ``minLength`` and surfaces ``invalid_request`` on MCP too (parity with
  REST's 400). The one honest residual: the paging defaults (``limit=1``,
  ``cursor=None``/``after=None``) are schema-VALID well-formed requests, so
  an MCP ``bench_list`` omitting them still succeeds — pinned below; that
  is a transport-default difference, not a validation gap.
- D4 event evidence: CLOSED (interface-errata slice) — every emitted event
  carries the contract's closed document ref ``{id, version, sha256}``
  (binding document for run-scoped kinds, bench configuration for
  lease/bench kinds, target package ref for registry kinds) and every
  served event validates against the vendored ``event`` def; free-form
  operational context (worker errors, retention counts, reasons) rides
  the gateway log, and change state stays with ``change_get``.
- D5 wire ``tools/list`` schemas are vendored-minus-``$defs`` (Task 1's
  accepted serve-time dereference deviation) — pinned here at the wire
  level, alongside the exactly-17 tool set with no admin twin.
- D6 failure-class expressibility: token-shaped rejections collapse to a
  transport 401 on MCP (no envelope can exist pre-auth — the WP02 map's 403
  semantics surface only at REST); the ``payload_too_large`` half is CLOSED
  (WP08 Task 5): the MCP adapter enforces the same ``max_json_bytes``
  ceiling over the tool-call arguments (canonically re-serialised — MCP
  arguments arrive parsed, unlike REST's raw bytes), so the class reaches
  both transports with identical envelopes.
- D7 token-shape probes (backfilled after review — the initial suite DROPPED
  the brief's one-expired + one-wrong-audience tokens; the omission is
  disclosed here and closed by tests): an expired token is 401
  ``unauthenticated`` with reason ``expired`` at REST and the D6
  transport-401 collapse on MCP; a wrong-audience token is 403 ``forbidden``
  at REST (the WP02 map carries audience rejections with the 403 semantics,
  not 401) and the same D6 collapse on MCP; and an stg-audience token used
  as ``approver_token`` fails closed 403 — approval authentication requires
  the detached ``gateway-admin`` audience (D2).
- Write-op equivalence: ``run_start`` is compared via its §9 idempotent
  replay (byte-identical envelope); the lease lifecycle's monotone fields
  are compared with exactly the mutating field masked (``sequence`` for
  create/renew — same lease identity via the §9 key; ``lease_id`` for
  release — two fixture-seeded leases, one released per transport).
- Error-envelope parity (D14 cheap half, WP09): every failure mints a
  fresh 16-hex ``correlation_id`` per request, so cross-transport error
  comparisons mask exactly that one field (each side must still be a valid
  mint); every other error field matches exactly.
- Unreachable failure classes, named and not faked: ``policy_denied``
  (``_bench_projection`` has no tripped source yet — the flag is hardcoded
  False until the WP08 hardware surface), ``gone``/``cursor_expired``/
  ``rate_limited``/``unavailable`` (no emitting path is
  reachable through a healthy app: ``cursor_expired`` has no emitter —
  retention ``trim_stream`` deletes a contiguous prefix, so a hole can
  never arise by construction, and the contract's §7 events paragraph
  assigns the one stale-cursor path there is, retention overtake, to
  ``event_gap`` (the overtake branch is its raise site); ``unavailable``
  needs an undecided apply crash or a worker-less gateway;
  ``internal_error`` needs an unexpected exception — reachable only by
  INJECTION, which is exactly what
  ``test_internal_error_parity_with_correlation_id`` does (a monkeypatched
  seam crash on both transports; the D13 one-construction-site pin).
  Monitor retention
  failures emit the ``evidence_gap`` EVENT KIND (Task 6), a different thing
  from the ``event_gap`` failure code.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from benchweave.content.store import ContentStore
from benchweave.interfaces.app import create_app
from benchweave.interfaces.identity import issue
from benchweave.interfaces.operations import Operations
from benchweave.state.store import Store
from benchweave.vendoring import active_contract_family

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "execution"
# D1 (issue #450 §3-D1): the corpus family resolves through the vendoring
# helper (manifest-active), never a version literal — the bump moves zero
# test literals here (#455's _validate_output_def precedent, made the rule).
CONTRACTS = active_contract_family("interface")
CATALOG = json.loads((CONTRACTS / "operation-catalog.json").read_text(encoding="utf-8"))
VENDORED_TOOLS = {
    t["name"]: t
    for t in json.loads((CONTRACTS / "mcp-tools.json").read_text(encoding="utf-8"))["tools"]
}


def _validate_event_def(event: dict[str, Any]) -> None:
    """D4 (interface-errata slice): validate a served event against the
    vendored ``event`` def — the closed evidence ref is only half the
    conformance claim; the whole envelope must validate."""
    from jsonschema import Draft202012Validator

    schema = json.loads((CONTRACTS / "interface.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema["$defs"]["event"]).validate(event)


def _validate_output_def(op_name: str, envelope: dict[str, Any]) -> None:
    """Row 4 (issue #450 §3.7): validate a served run/lease success envelope
    against the vendored ``<op>_output`` def — parity anchors to the corpus,
    not the sibling transport (CON-5/A13; the WP07 lesson: a seam-shape
    fault present on BOTH sides passes transport-to-transport comparison).
    Same Draft202012Validator over ``interface.schema.json`` as
    ``_validate_event_def``; the schema dir is ``active_contract_family``
    (derived from the corpus manifest, never a version literal) so the arm
    survives the interface bump unedited and cannot lag the active corpus.
    D5 (issue #450 §3-D5) closed the named gap: the paged ``*_list``/
    ``events_get`` output defs validate through this same helper — the
    corpus anchors every captured success envelope this suite reads."""
    from jsonschema import Draft202012Validator

    family = active_contract_family("interface")
    schema = json.loads((family / "interface.schema.json").read_text(encoding="utf-8"))
    # The ``*_output`` defs carry internal ``$ref``s ("#/$defs/run", ...), so
    # the def cannot validate standalone (PointerToNowhere — measured); the
    # synthetic root re-anchors the document's ``$defs`` under the def.
    subschema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$ref": f"#/$defs/{op_name}_output",
        "$defs": schema["$defs"],
    }
    Draft202012Validator(subschema).validate(envelope)


def _validate_corpus_output(op_name: str, envelope: dict[str, Any]) -> None:
    """The row-4 arm: a served run/lease envelope must satisfy the vendored
    ``<op>_output`` def, or the suite reds naming the drifted key. The
    planted-fault arm ``test_corpus_output_mirror_catches_seam_shape_fault``
    proves the refusal mechanically (issue #450 §8)."""
    _validate_output_def(op_name, envelope)


OPS = {op["name"]: op for op in CATALOG["operations"]}
SHARED_OPS = [op for op in CATALOG["operations"] if op["mcp_tool"]]
REST_ONLY_OPS = [op for op in CATALOG["operations"] if not op["mcp_tool"]]

SECRET = b"wp07-task-ten-secret"
NOW_ISO = "2026-09-12T00:00:00Z"
NOW_EPOCH = 1_800_000_000
LIMITS: dict[str, int] = {
    "max_json_bytes": 1048576,
    "max_page_size": 1000,
    "max_chunk_bytes": 65536,
    "max_lease_ms": 600000,
    "min_poll_ms": 100,
    "max_admission_ms": 5000,
}
BENCH = "sim-bench"
_CORRELATION_ID = re.compile(r"^[0-9a-f]{16}$")  # errors.failure mint — every envelope (D14)
# D14-details (interface-errata slice): the closed six-key object every
# context-free failure serves — findings empty, watermarks honestly null.
_CLOSED_EMPTY_DETAILS: dict[str, object] = {
    "findings": [],
    "current_revision": None,
    "stream_id": None,
    "oldest_sequence": None,
    "current_sequence": None,
    "retry_after_ms": None,
}
DEVICE = "dev.benchweave.sim-controller"  # bootstrap keys rows by descriptor id
BINDING_SHA = hashlib.sha256((FIXTURES / "run-binding.json").read_bytes()).hexdigest()
BINDING_REF = {"id": "req-voltage-check-1", "version": "1.0.0", "sha256": BINDING_SHA}
ARTIFACT_BYTES = b"0123456789abcdefghij"  # 20 bytes — chunk reassembly target
TARGET_REF = {"id": "t10", "version": "1", "sha256": "0" * 64}
RUN_REQUEST = "req-voltage-check-1"  # §5 (D9): must equal the binding doc's own request_id


def _token(
    principal: str,
    scopes: set[str],
    *,
    audience: str = "stg",
    expires: int = NOW_EPOCH + 3600,
) -> str:
    return issue(
        SECRET,
        principal=principal,
        audience=audience,
        scopes=scopes,
        expires_at=expires,
    )


# One principal owns the seeded §9 keys; tiers differ only by scope.
OBSERVE = _token("parity", {"stg:observe"})
CONTROL = _token("parity", {"stg:control"})
ADMIN = _token("parity", {"stg:admin"})
# D7 probes (review backfill): the brief's expired + wrong-audience tokens.
EXPIRED = _token("parity-late", {"stg:admin"}, expires=NOW_EPOCH - 1)
FOREIGN_AUDIENCE = _token("parity-elsewhere", {"stg:admin"}, audience="gateway-admin")


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _masked_error(envelope: dict[str, Any]) -> dict[str, Any]:
    """Error object minus the per-envelope ``correlation_id`` mint (D14)."""
    return {k: v for k, v in envelope["error"].items() if k != "correlation_id"}


# --- module gateway: one live app, both transports, seeded state -------------


def _boot(app: FastAPI) -> tuple[uvicorn.Server, threading.Thread, int]:
    """Task 8's loopback boot: real port, lifespan-run (worker + bootstrap)."""
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if getattr(server, "started", False):
            break
        time.sleep(0.05)
    assert getattr(server, "started", False), "uvicorn did not start"
    servers = server.servers
    assert servers is not None, "uvicorn did not bind within 10s"
    return server, thread, servers[0].sockets[0].getsockname()[1]


def _store_approval(
    content: ContentStore, change_id: str, expected_generation: int
) -> dict[str, str]:
    """One approval document binding ``change_id`` at one generation (Task 7)."""
    body = {
        "change_id": change_id,
        "expected_generation": expected_generation,
        "approver_principal": "approver-10",
        "policy_version": "1",
    }
    raw = json.dumps(body, sort_keys=True).encode()
    sha = hashlib.sha256(raw).hexdigest()
    content.put_document(raw, sha, body, "urn:stg:approval", NOW_ISO)
    return {"id": f"approval-{change_id}", "version": "1", "sha256": sha}


APPROVER_TOKEN = _token("approver-10", {"stg:admin"}, audience="gateway-admin")


@pytest.fixture(scope="module")
def gateway(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SimpleNamespace]:
    """Seed the whole inventory the matrix reads, in generation-fence order.

    Pre-boot (content store): one artifact + one evidence row. Post-boot via
    REST (admin principal ``parity``): one run driven to a truthful terminal
    by the app's real worker (the run_start replay case and run_get/run_find/
    run_cancel all compare its STABLE terminal projection), plus three leases
    at generation 1 — one for the renew case, two to be released one per
    transport. Generation stays 1 until the admin pins late in the module.
    """
    tmp_path = tmp_path_factory.mktemp("task10-parity")
    store = Store.open(tmp_path / "state.db", check_same_thread=False)
    content = ContentStore(store)
    artifact_id = content.put_artifact(ARTIFACT_BYTES, NOW_ISO)
    evidence_id = content.put_evidence(
        "document",
        {"id": "ev-doc", "version": "1", "sha256": "0" * 64},
        artifact_id,
        None,
        NOW_ISO,
    )
    # §6 (WP08 Task 5): lease creation now rejects a bench that already
    # holds live authority, so the module's lease inventory spreads over
    # dedicated spare benches (seeded pre-boot, the rest_routes pattern):
    # the renew lease stays on the bootstrap bench; the two release-
    # fixture leases and the create-parity bench get their own.
    for spare in ("parity-rel-a", "parity-rel-b", "parity-create"):
        store.bump_generation(spare, NOW_ISO)
        store.put_bench(spare, 1, "observation", "{}", "proprietary", NOW_ISO)
    app = create_app(
        store=store,
        content=content,
        secret=SECRET,
        limits=LIMITS,
        gateway_id="gw-task10",
        fixtures_dir=FIXTURES,
        now_iso=lambda: NOW_ISO,
        now_epoch=lambda: NOW_EPOCH,
    )
    server, thread, port = _boot(app)
    base = f"http://127.0.0.1:{port}"
    with httpx.Client(base_url=base, timeout=10.0) as client:
        started = client.post(
            f"/v1/benches/{BENCH}/runs",
            headers=_bearer(ADMIN),
            json={
                "request_id": RUN_REQUEST,
                "binding_ref": BINDING_REF,
                "expected_generation": 1,
                "lease_id": None,
            },
        )
        assert started.status_code == 202, started.text
        run_id = started.json()["data"]["run_id"]
        final = _poll_terminal(client, run_id)
        assert final["outcome"] == "passed", final

        leases: dict[str, str] = {}
        for name, bench, request in (
            ("renew", BENCH, "req-parity-lease-renew"),
            ("rel_a", "parity-rel-a", "req-parity-lease-rel-a"),
            ("rel_b", "parity-rel-b", "req-parity-lease-rel-b"),
        ):
            created = client.post(
                f"/v1/benches/{bench}/leases",
                headers=_bearer(CONTROL),
                json={
                    "request_id": request,
                    "expected_generation": 1,
                    "duration_ms": 60000,
                },
            )
            assert created.status_code == 201, created.text
            leases[name] = created.json()["data"]["lease_id"]

        yield SimpleNamespace(
            client=client,
            base=base,
            port=port,
            store=store,
            content=content,
            run_id=run_id,
            leases=leases,
            artifact_id=artifact_id,
            evidence_id=evidence_id,
        )
    server.should_exit = True
    thread.join(timeout=5)
    store.close()


@pytest.fixture(autouse=True)
def _release_unresolved_changes(gateway: SimpleNamespace) -> None:
    """Issue #696: the seam now inhibits control on a bench holding a
    failed/unknown change. This module shares one bench across many tests and
    does not test inhibition, so each test starts from a clean bench — the
    failed/unknown change rows an earlier test left are removed. A throwaway
    temp DB is test isolation; the durable-audit rule governs production, not
    a fixture reset."""
    gateway.store.connection.execute("DELETE FROM changes WHERE state IN ('failed', 'unknown')")


def _poll_terminal(client: httpx.Client, run_id: str) -> dict[str, Any]:
    """Poll run_get to a terminal projection (the stable read parity needs)."""
    deadline = time.monotonic() + 60.0
    while True:
        resp = client.get(f"/v1/runs/{run_id}", headers=_bearer(ADMIN))
        assert resp.status_code == 200, resp.text
        data: dict[str, Any] = resp.json()["data"]
        if data["state"] == "terminal":
            return data
        assert time.monotonic() < deadline, f"run never reached terminal: {data}"
        time.sleep(0.2)


def _live_generation(gw: SimpleNamespace, bench_id: str = BENCH) -> int:
    """Read the bench's live generation over REST: ``bench_get`` →
    ``data.generation``. This is the module's one reader for the generation
    fences its pins present (#280): the read the retry-honesty pin
    introduced, now in one place.

    ``gateway`` is module-scoped, so whether an earlier test's apply has
    advanced a bench depends on which tests ran before on this worker. A
    literal is right only in the orders that leave the bench where the
    literal assumes (the 2/2 shard flip on PR #277); a read is right in
    every order — it is taken from this worker's own gateway at the point
    of use. The fixture's own literals are construction, not pins: it seeds
    each bench at generation 1 and fences its seeding calls against that.
    The REST value is the bench ROW's copy: both production bump sites
    (bootstrap, ``_dispatch_change``) refresh the row, so it equals the
    canonical generations table every fence compares against.

    Two arms keep a literal instead (#280). The ``conflict`` case of
    ``test_failure_classes_match_on_both_transports``: its ``999`` makes
    the arm see the generation fence, but the arm would stay green on the
    binding request-id refusal behind it, so a read there changes nothing
    the arm can see. ``test_change_apply_stored_generation_fence``: its
    apply presents a generation that differs from the change record's, and
    the arm asserts that refusal's message."""
    resp = gw.client.get(f"/v1/benches/{bench_id}", headers=_bearer(ADMIN))
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["generation"])


# --- MCP client (Task 8's frame pattern: session + SSE-aware post) ----------


def _post(
    port: int, payload: dict[str, Any], headers: dict[str, str] | None = None
) -> tuple[int, dict[str, Any] | None]:
    """POST one JSON-RPC frame; parse JSON or SSE framing; status always kept.

    httpx, not urllib: urllib always sends ``Connection: close``, so a 401
    the server writes without reading the request body closes a socket with
    unread input; Windows answers that with a reset that discards the
    buffered 401 (WinError 10053) under load (#143)."""
    response = httpx.post(
        f"http://127.0.0.1:{port}/mcp",
        content=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **(headers or {}),
        },
        timeout=10.0,
    )
    status = response.status_code
    if status >= 400:  # transport-level rejections (401)
        return status, None
    raw = response.text
    content_type = response.headers.get("Content-Type", "")
    if not raw.strip():
        return status, None
    if content_type.startswith("text/event-stream"):
        data_line = next(line for line in raw.splitlines() if line.startswith("data:"))
        raw = data_line[5:]
    return status, json.loads(raw)


def _initialize(port: int, headers: dict[str, str]) -> tuple[int, str | None]:
    """One MCP initialize frame -> (status, session id); a rejected token
    surfaces as HTTP 401 with no session (the transport's only expression).
    httpx for the reason given on ``_post``."""
    response = httpx.post(
        f"http://127.0.0.1:{port}/mcp",
        content=json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "task10", "version": "0"},
                },
            }
        ).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **headers,
        },
        timeout=10.0,
    )
    if response.status_code >= 400:
        return response.status_code, None
    return response.status_code, response.headers.get("mcp-session-id")


def _call(port: int, tool: str, arguments: dict[str, Any], token: str) -> dict[str, Any]:
    """One tools/call on a fresh session -> the contract envelope."""
    headers = _bearer(token)
    status, session = _initialize(port, headers)
    assert status == 200 and session is not None, (status, session)
    ack = _post(
        port,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"Mcp-Session-Id": session, **headers},
    )
    assert ack[0] in (200, 202), ack
    status, body = _post(
        port,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
        {"Mcp-Session-Id": session, **headers},
    )
    assert status == 200, (status, body)
    assert body is not None and "result" in body, body
    result = body["result"]
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        found: dict[str, Any] = structured
        return found
    envelope: dict[str, Any] = json.loads(result["content"][0]["text"])
    return envelope


def _call_result(port: int, tool: str, arguments: dict[str, Any], token: str) -> dict[str, Any]:
    """One tools/call on a fresh session -> the RAW JSON-RPC result object
    (``isError`` flag included, not just the contract envelope)."""
    headers = _bearer(token)
    status, session = _initialize(port, headers)
    assert status == 200 and session is not None, (status, session)
    ack = _post(
        port,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"Mcp-Session-Id": session, **headers},
    )
    assert ack[0] in (200, 202), ack
    status, body = _post(
        port,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
        {"Mcp-Session-Id": session, **headers},
    )
    assert status == 200, (status, body)
    assert body is not None and "result" in body, body
    result: dict[str, Any] = body["result"]
    return result


def _rest(
    gw: SimpleNamespace,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    token: str,
) -> tuple[int, dict[str, Any]]:
    resp = gw.client.request(method, path, json=body, headers=_bearer(token))
    return resp.status_code, resp.json()


def _fill(value: Any, ids: dict[str, Any]) -> Any:
    """Resolve ``"{name}"`` sentinels from ``ids`` (Task 9's matrix pattern)."""
    if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
        return ids[value[1:-1]]
    if isinstance(value, dict):
        return {key: _fill(item, ids) for key, item in value.items()}
    return value


# --- wire tools/list: exactly 17, no admin twin, vendored-minus-$defs (D5) ---


def test_wire_tools_list_exact_set_and_schemas(gateway: SimpleNamespace) -> None:
    headers = _bearer(OBSERVE)
    status, session = _initialize(gateway.port, headers)
    assert status == 200 and session is not None
    status, body = _post(
        gateway.port,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"Mcp-Session-Id": session, **headers},
    )
    assert status == 200 and body is not None, body
    wire_tools = body["result"]["tools"]
    names = {tool["name"] for tool in wire_tools}
    assert names == {op["mcp_tool"] for op in SHARED_OPS}
    assert len(names) == 17
    for op in REST_ONLY_OPS:
        assert f"stg_v1_{op['name']}" not in names  # admin ops have no MCP twin
    for tool in wire_tools:
        vendored = VENDORED_TOOLS[tool["name"]]["inputSchema"]
        assert tool["inputSchema"] == {
            key: value for key, value in vendored.items() if key != "$defs"
        }, f"{tool['name']} wire schema drifted (D5 pin: vendored minus $defs)"
        # The handlers carry docstrings, and FastMCP serves ``__doc__`` whenever
        # no explicit description reaches it. What keeps the wire on the vendored
        # text is the explicit ``description=`` in ``_register`` plus FastMCP's
        # precedence; an empty vendored description would also be served as-is.
        description = VENDORED_TOOLS[tool["name"]]["description"]
        assert description, f"{tool['name']} has no vendored description to serve"
        assert tool["description"] == description, (
            f"{tool['name']} wire description drifted from the vendored corpus"
        )


# --- per-operation success parity: FULL envelope equality --------------------


EXACT_CASES: dict[str, dict[str, Any]] = {
    # op -> rest (method, path, body), mcp tool arguments, token tier.
    # Every read compares a stable projection; run_cancel's response is the
    # terminal projection (worker cancel on a finished run is a documented
    # no-op), so firing it on both transports is byte-comparable.
    "gateway_info": {
        "rest": ("get", "/v1", None),
        "mcp": {},
        "token": OBSERVE,
    },
    "bench_list": {
        "rest": ("get", "/v1/benches?limit=10&cursor=", None),
        "mcp": {"limit": 10, "cursor": None},
        "token": OBSERVE,
    },
    "bench_get": {
        "rest": ("get", f"/v1/benches/{BENCH}", None),
        "mcp": {"bench_id": BENCH},
        "token": OBSERVE,
    },
    "device_list": {
        "rest": ("get", f"/v1/benches/{BENCH}/devices?limit=10&cursor=", None),
        "mcp": {"bench_id": BENCH, "limit": 10, "cursor": None},
        "token": OBSERVE,
    },
    "device_get": {
        "rest": ("get", f"/v1/benches/{BENCH}/devices/{DEVICE}", None),
        "mcp": {"bench_id": BENCH, "device_id": DEVICE},
        "token": OBSERVE,
    },
    "document_get": {
        "rest": ("get", "/v1/documents/{sha}", None),
        "mcp": {"sha256": "{sha}"},
        "token": OBSERVE,
    },
    "run_check": {
        "rest": ("post", f"/v1/benches/{BENCH}/run-checks", {"binding_ref": BINDING_REF}),
        "mcp": {"bench_id": BENCH, "binding_ref": BINDING_REF},
        "token": CONTROL,
    },
    # OBSERVE is the tier pin (D1): the catalog declares run_get observe.
    "run_get": {
        "rest": ("get", "/v1/runs/{run_id}", None),
        "mcp": {"run_id": "{run_id}"},
        "token": OBSERVE,
    },
    "run_find": {
        "rest": ("get", f"/v1/requests/{RUN_REQUEST}", None),
        "mcp": {"request_id": RUN_REQUEST},
        "token": CONTROL,
    },
    "run_cancel": {
        "rest": (
            "post",
            "/v1/runs/{run_id}/cancellations",
            {"request_id": "req-parity-cancel", "reason": "parity"},
        ),
        "mcp": {
            "run_id": "{run_id}",
            "request_id": "req-parity-cancel",
            "reason": "parity",
        },
        "token": CONTROL,
    },
    "events_get": {
        "rest": ("get", f"/v1/benches/{BENCH}/events?after=&limit=10", None),
        "mcp": {"bench_id": BENCH, "after": None, "limit": 10},
        "token": OBSERVE,
    },
    "evidence_get": {
        "rest": ("get", "/v1/evidence/{evidence_id}", None),
        "mcp": {"evidence_id": "{evidence_id}"},
        "token": OBSERVE,
    },
    "artifact_read": {
        "rest": ("get", "/v1/artifacts/{artifact_id}/chunks?offset=0&length=64", None),
        "mcp": {"artifact_id": "{artifact_id}", "offset": 0, "length": 64},
        "token": OBSERVE,
    },
}
WRITE_LIFECYCLE_OPS = {"lease_create", "lease_release", "lease_renew", "run_start"}
assert set(EXACT_CASES) == {op["name"] for op in SHARED_OPS} - WRITE_LIFECYCLE_OPS, (
    "matrix must cover every shared op except the four write-lifecycle ops"
)
# Row 4 (issue #450): the run/lease ops whose served envelopes anchor to the
# corpus output defs inside the EXACT_CASES matrix. The write-lifecycle ops'
# dedicated tests carry their own arms. D5 (§3-D5) folded the paged pages
# in: bench_list/device_list/events_get validate through the same helper.
_CORPUS_OUTPUT_OPS = {
    "bench_list",
    "device_list",
    "events_get",
    "run_cancel",
    "run_check",
    "run_find",
    "run_get",
}


@pytest.mark.parametrize("op_name", sorted(EXACT_CASES))
def test_rest_and_mcp_agree_per_operation(gateway: SimpleNamespace, op_name: str) -> None:
    case = EXACT_CASES[op_name]
    seed = {
        "sha": BINDING_SHA,
        "run_id": gateway.run_id,
        "evidence_id": gateway.evidence_id,
        "artifact_id": gateway.artifact_id,
    }
    method, path, body = case["rest"]
    status, rest_json = _rest(
        gateway, method, path.format(**seed), _fill(body, seed), case["token"]
    )
    assert status == OPS[op_name]["success_status"], (op_name, rest_json)
    assert rest_json["ok"] is True, op_name
    mcp_json = _call(
        gateway.port,
        OPS[op_name]["mcp_tool"],
        _fill(case["mcp"], seed),
        case["token"],
    )
    # Contract §2: MCP structuredContent carries the same STG result — the
    # FULL data envelope, field for field, not a shape sample.
    assert mcp_json == rest_json, op_name
    # Row 4 + D5 (issue #450): the captured envelopes anchor to the corpus
    # output defs, not only to each other (CON-5/A13: the WP07 lesson).
    if op_name in _CORPUS_OUTPUT_OPS:
        _validate_corpus_output(op_name, rest_json)
    # Row 3 (issue #450 §3.3): the echo's teeth. ``limit`` is schema-optional
    # (the PATCH pattern), so schema validity alone cannot prove the echo —
    # presence and integer type are asserted per page, on the REST side; the
    # full-envelope equality above carries the same field to MCP (one seam).
    if op_name in {"bench_list", "device_list", "events_get"}:
        limit = rest_json["data"]["limit"]
        assert isinstance(limit, int) and not isinstance(limit, bool), (
            op_name,
            limit,
        )


# --- D1: run_get tier pinned at observe (catalog authority) ------------------


def test_run_get_catalog_tier_observe_control_hierarchy(
    gateway: SimpleNamespace,
) -> None:
    """Catalog declares observe; the hierarchy still admits control/admin."""
    for token in (OBSERVE, CONTROL, ADMIN):
        status, rest_json = _rest(gateway, "get", f"/v1/runs/{gateway.run_id}", None, token)
        assert status == 200 and rest_json["ok"] is True, (token, rest_json)
        assert _call(gateway.port, "stg_v1_run_get", {"run_id": gateway.run_id}, token) == (
            rest_json
        )
        _validate_corpus_output("run_get", rest_json)


# --- write-lifecycle parity ---------------------------------------------------


def test_run_start_replay_parity(gateway: SimpleNamespace) -> None:
    """§9 replay: the same request id + binding pin returns the ORIGINAL run
    (no second enqueue), so both transports answer byte-identically.

    Load-bearing (#280): the generation fence is READ live, once, for the
    one logical request both transports fire. ``run_start`` fences the bench
    generation BEFORE the §9 replay lookup, so the read decides this pin
    only in an order that puts a change's apply to the bench before it.
    Measured with the literal restored. Red under the generation-advanced
    arm (a real apply before the body). Red under a flipped module order,
    where the approver-token pin's successful apply runs before this pin:
    4 of 4 serial runs and, sharded with a foreign module first, only the
    splits that put that apply on this pin's worker (8 of 8 runs at -n 2,
    1 of 13 at -n 4, 0 of 8 at -n auto). Green alone and in module order,
    and green in 25 sharded runs that keep module order, where no split can
    put that apply before this pin. With the read, every one of those
    orders is green (8 of 8 in the flipped -n 2 shape), and reader
    sabotage (live + 1) reds it. The red-then-green proof exists for the
    advanced arm and the flipped order, and for no other order run."""
    gen = _live_generation(gateway)
    status, rest_json = _rest(
        gateway,
        "post",
        f"/v1/benches/{BENCH}/runs",
        {
            "request_id": RUN_REQUEST,
            "binding_ref": BINDING_REF,
            "expected_generation": gen,
            "lease_id": None,
        },
        CONTROL,
    )
    assert status == 202, rest_json
    assert rest_json["data"]["run_id"] == gateway.run_id
    assert rest_json["data"]["state"] == "terminal"
    mcp_json = _call(
        gateway.port,
        "stg_v1_run_start",
        {
            "bench_id": BENCH,
            "request_id": RUN_REQUEST,
            "binding_ref": BINDING_REF,
            "expected_generation": gen,
            "lease_id": None,
        },
        CONTROL,
    )
    assert mcp_json == rest_json
    _validate_corpus_output("run_start", rest_json)


def test_lease_create_parity(gateway: SimpleNamespace) -> None:
    """Same §9 key on both transports names the SAME lease identity; only the
    monotone fencing ``sequence`` differs (masked — the one mutating field).
    §6 (WP08 Task 5): one live manual lease per bench, so the REST lease is
    released before the MCP twin mints — the same §9 key then re-issues the
    same lease id on the now-idle spare bench.

    Load-bearing under one order only (#280): the generation fence is READ
    live for the spare bench, one read for both transports (neither a lease
    nor its release moves the generation). Measured with the literal
    restored: red under the generation-advanced arm alone (a real apply to
    the spare bench before the body; 409 at the fence). Green alone, in
    module order, in a flipped module order and in 5 sharded orders. No
    test in this module applies a change to the spare bench, so no order of
    its own tests produces that state. With the read, every one of those
    orders is green, and reader sabotage (live + 1) reds it. The
    red-then-green proof exists for that arm and for no other order run."""
    bench = "parity-create"
    body = {
        "request_id": "req-parity-lease-create",
        "expected_generation": _live_generation(gateway, bench),
        "duration_ms": 60000,
    }
    rest_status, rest_json = _rest(gateway, "post", f"/v1/benches/{bench}/leases", body, CONTROL)
    assert rest_status == 201, rest_json
    released = _rest(
        gateway,
        "post",
        f"/v1/leases/{rest_json['data']['lease_id']}/releases",
        {"request_id": "req-parity-lease-create-rel", "reason": "parity spare"},
        CONTROL,
    )
    assert released[1]["ok"], released
    mcp_json = _call(
        gateway.port,
        "stg_v1_lease_create",
        {"bench_id": bench, **body},
        CONTROL,
    )
    assert rest_json["ok"] and mcp_json["ok"]
    assert rest_json["data"]["lease_id"] == mcp_json["data"]["lease_id"]
    masked = [{**env["data"], "sequence": None} for env in (rest_json, mcp_json)]
    assert masked[0] == masked[1]
    assert rest_json["data"]["sequence"] != mcp_json["data"]["sequence"]
    _validate_corpus_output("lease_create", rest_json)
    _validate_corpus_output("lease_create", mcp_json)


def test_lease_release_parity(gateway: SimpleNamespace) -> None:
    """Two fixture-seeded leases, one released per transport: identical
    released-envelope shape; the §9-derived ``lease_id``, the bench-wide
    fencing ``sequence`` and the (now distinct, §6 one-live-lease-per-bench)
    spare benches are masked."""
    rest_status, rest_json = _rest(
        gateway,
        "post",
        f"/v1/leases/{gateway.leases['rel_a']}/releases",
        {"request_id": "req-parity-release-rest", "reason": "done"},
        CONTROL,
    )
    mcp_json = _call(
        gateway.port,
        "stg_v1_lease_release",
        {
            "lease_id": gateway.leases["rel_b"],
            "request_id": "req-parity-release-mcp",
            "reason": "done",
        },
        CONTROL,
    )
    assert rest_status == 200 and rest_json["ok"] and mcp_json["ok"]
    assert rest_json["data"]["state"] == mcp_json["data"]["state"] == "released"
    # All three differ by construction: §9-derived lease ids name different
    # leases, bench-wide fencing sequences are monotone per issue, and the
    # two leases live on different spare benches (§6).
    masked = [
        {**env["data"], "lease_id": None, "sequence": None, "bench_id": None}
        for env in (rest_json, mcp_json)
    ]
    assert masked[0] == masked[1]
    _validate_corpus_output("lease_release", rest_json)
    _validate_corpus_output("lease_release", mcp_json)


def test_lease_renew_parity(gateway: SimpleNamespace) -> None:
    """Renew twice (REST at sequence S, MCP at S+1): same lease identity and
    frozen-clock expiry; only the fencing ``sequence`` advances (masked).
    The live sequence is read from the store — the fixture run's coordinator
    reservation consumed sequence 1, so no sequence is positionally knowable."""
    current = next(
        lease.sequence
        for lease in gateway.store.list_leases(BENCH)
        if lease.lease_id == gateway.leases["renew"] and lease.state == "active"
    )
    rest_status, rest_json = _rest(
        gateway,
        "post",
        f"/v1/leases/{gateway.leases['renew']}/renewals",
        {
            "request_id": "req-parity-renew-rest",
            "sequence": current,
            "duration_ms": 60000,
        },
        CONTROL,
    )
    assert rest_status == 200, rest_json
    next_sequence = rest_json["data"]["sequence"]
    mcp_json = _call(
        gateway.port,
        "stg_v1_lease_renew",
        {
            "lease_id": gateway.leases["renew"],
            "request_id": "req-parity-renew-mcp",
            "sequence": next_sequence,
            "duration_ms": 60000,
        },
        CONTROL,
    )
    assert mcp_json["ok"], mcp_json
    assert mcp_json["data"]["lease_id"] == rest_json["data"]["lease_id"]
    masked = [{**env["data"], "sequence": None} for env in (rest_json, mcp_json)]
    assert masked[0] == masked[1]
    assert mcp_json["data"]["sequence"] == next_sequence + 1
    _validate_corpus_output("lease_renew", rest_json)
    _validate_corpus_output("lease_renew", mcp_json)


def test_lease_renew_replay_parity(gateway: SimpleNamespace) -> None:
    """§6 duplicate-renewal (D13 batch B): "a duplicate request returns the
    same renewal, not an extra extension" — the §9 request-key idiom, both
    transports. The REST renewal files the key (principal parity +
    lease_renew + request id); the MCP call with the SAME request replays
    it byte-identically instead of a second extension."""
    current = next(
        lease.sequence
        for lease in gateway.store.list_leases(BENCH)
        if lease.lease_id == gateway.leases["renew"] and lease.state == "active"
    )
    body = {
        "request_id": "req-parity-renew-replay",
        "sequence": current,
        "duration_ms": 60000,
    }
    rest_status, rest_json = _rest(
        gateway,
        "post",
        f"/v1/leases/{gateway.leases['renew']}/renewals",
        body,
        CONTROL,
    )
    assert rest_status == 200, rest_json
    mcp_json = _call(
        gateway.port,
        "stg_v1_lease_renew",
        {"lease_id": gateway.leases["renew"], **body},
        CONTROL,
    )
    assert mcp_json == rest_json  # the replay, byte-identical
    # No second extension: exactly one active row at the renewal's sequence.
    active = [
        lease.sequence
        for lease in gateway.store.list_leases(BENCH)
        if lease.lease_id == gateway.leases["renew"] and lease.state == "active"
    ]
    assert active == [rest_json["data"]["sequence"]]
    _validate_corpus_output("lease_renew", rest_json)


# --- row 4 (#450): the named planted-fault arm ---------------------------------


def test_corpus_output_mirror_catches_seam_shape_fault(
    gateway: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 4's planted fault (issue #450 §8): a seam-shape fault — the run
    projection missing the required ``revision`` — passes the
    sibling-transport comparison (BOTH transports serve the faulted shape:
    the measured hole the issue names), and the corpus-output mirror catches
    it BY NAME. Kill rule (#450 §8): a mirror that passes the planted fault
    reads the wrong def; this arm reds that state."""
    from jsonschema.exceptions import ValidationError

    import benchweave.interfaces.operations as operations_module

    original = operations_module.Operations.run_get

    def stripped(self: Operations, identity: Any, run_id: str) -> dict[str, Any]:
        """The planted fault: serve the run projection minus ``revision``.
        The seam returns the BARE projection — the ``{ok, data}`` envelope is
        the adapters' wrapping, so the key is stripped at the seam's level."""
        projection = original(self, identity, run_id)
        assert "revision" in projection, "fault target absent — arm mis-aimed"
        return {key: value for key, value in projection.items() if key != "revision"}

    monkeypatch.setattr(operations_module.Operations, "run_get", stripped)

    status, rest_json = _rest(gateway, "get", f"/v1/runs/{gateway.run_id}", None, ADMIN)
    assert status == 200 and rest_json["ok"], rest_json
    mcp_json = _call(gateway.port, "stg_v1_run_get", {"run_id": gateway.run_id}, ADMIN)
    # The hole, preserved on the record: the sibling transports still agree
    # on the faulted shape — transport-to-transport parity cannot see it.
    assert mcp_json == rest_json, (
        "faulted shapes diverged — transports no longer agree on the fault"
    )
    # The corpus anchor refuses the fault, naming the missing key: the
    # oneOf's top message summarizes ("not valid under any of the given
    # schemas" — measured); the required-key detail rides the branch errors
    # in ``context``, so the name-claim reads both.
    with pytest.raises(ValidationError) as caught:
        _validate_corpus_output("run_get", rest_json)
    detail = (
        str(caught.value) + " | " + " | ".join(str(sub) for sub in (caught.value.context or ()))
    )
    assert "revision" in detail, caught.value


# --- rows 1b/2/3/5 + D2/D4/F4 (issue #450 §3, the folded revision) ------------


def test_paged_limit_echo_is_the_clamped_value_on_both_transports(
    gateway: SimpleNamespace,
) -> None:
    """Row 3 (issue #450 §3.3): the effective-limit echo. A request above
    ``max_page_size`` clamps at the adapter, and BOTH transports serve the
    clamped value beside the page — one seam emission (A13), so the two
    envelopes agree; the clamp itself is the arm's oracle (5000 -> 1000)."""
    for tool, rest_path, arguments in (
        ("stg_v1_bench_list", "/v1/benches?limit=5000&cursor=", {"limit": 5000}),
        (
            "stg_v1_device_list",
            f"/v1/benches/{BENCH}/devices?limit=5000&cursor=",
            {"bench_id": BENCH, "limit": 5000},
        ),
        (
            "stg_v1_events_get",
            f"/v1/benches/{BENCH}/events?after=&limit=5000",
            {"bench_id": BENCH, "after": None, "limit": 5000},
        ),
    ):
        _, rest_json = _rest(gateway, "get", rest_path, None, OBSERVE)
        mcp_json = _call(gateway.port, tool, arguments, OBSERVE)
        assert rest_json["ok"] and mcp_json["ok"], (tool, rest_json, mcp_json)
        assert rest_json["data"]["limit"] == LIMITS["max_page_size"], tool
        assert mcp_json == rest_json, tool
        _validate_corpus_output(
            {
                "stg_v1_bench_list": "bench_list",
                "stg_v1_device_list": "device_list",
                "stg_v1_events_get": "events_get",
            }[tool],
            rest_json,
        )


def test_paged_corpus_arms_catch_planted_page_faults(
    gateway: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D5's teeth (issue #450 §3-D5): the paged corpus arms refuse, by name,
    the three planted page faults — a dropped ``next_cursor``, a string
    ``limit``, and a page served without the echo at all. An arm that passes
    its planted fault reads the wrong def or lacks the presence assert —
    that state reds here, not in review."""
    from jsonschema.exceptions import ValidationError

    import benchweave.interfaces.operations as operations_module

    original = operations_module.Operations.bench_list

    def without_cursor(
        self: Operations, identity: Any, *, limit: int, cursor: str | None
    ) -> dict[str, Any]:
        """Fault 1: the page minus ``next_cursor``."""
        page = dict(original(self, identity, limit=limit, cursor=cursor))
        assert "next_cursor" in page, "fault target absent — arm mis-aimed"
        del page["next_cursor"]
        return page

    monkeypatch.setattr(operations_module.Operations, "bench_list", without_cursor)
    status, rest_json = _rest(gateway, "get", "/v1/benches?limit=10&cursor=", None, OBSERVE)
    assert status == 200 and rest_json["ok"], rest_json
    with pytest.raises(ValidationError) as caught:
        _validate_corpus_output("bench_list", rest_json)
    assert "next_cursor" in str(caught.value) + str(
        [str(sub) for sub in (caught.value.context or ())]
    ), caught.value
    monkeypatch.undo()

    def string_limit(
        self: Operations, identity: Any, *, limit: int, cursor: str | None
    ) -> dict[str, Any]:
        """Fault 2: the echo served as a string."""
        page = dict(original(self, identity, limit=limit, cursor=cursor))
        page["limit"] = str(page["limit"])
        return page

    monkeypatch.setattr(operations_module.Operations, "bench_list", string_limit)
    status, rest_json = _rest(gateway, "get", "/v1/benches?limit=10&cursor=", None, OBSERVE)
    assert status == 200 and rest_json["ok"], rest_json
    with pytest.raises(ValidationError):
        _validate_corpus_output("bench_list", rest_json)
    monkeypatch.undo()

    def echoless(
        self: Operations, identity: Any, *, limit: int, cursor: str | None
    ) -> dict[str, Any]:
        """Fault 3: a schema-VALID page with no echo — schema validity alone
        cannot prove the echo (limit is optional); the presence assert is
        the only tooth that catches this fault."""
        page = dict(original(self, identity, limit=limit, cursor=cursor))
        del page["limit"]
        return page

    monkeypatch.setattr(operations_module.Operations, "bench_list", echoless)
    status, rest_json = _rest(gateway, "get", "/v1/benches?limit=10&cursor=", None, OBSERVE)
    assert status == 200 and rest_json["ok"], rest_json
    _validate_corpus_output("bench_list", rest_json)  # optional field: schema-clean
    # Fold row 17 (issue #450): the third leg invokes the REAL echo arm —
    # the clamp oracle above, with its own REST and MCP calls — instead of
    # a copy of its assert; under the fault the arm itself must red (its
    # subscript on the omitted key), so this leg cannot stay green while
    # the real arm rots.
    with pytest.raises((KeyError, AssertionError)):
        test_paged_limit_echo_is_the_clamped_value_on_both_transports(gateway)


def test_document_get_serves_origin_per_document_family(
    gateway: SimpleNamespace,
) -> None:
    """Row 5 (issue #450 §3.4): the provenance twin on every document_get
    success, census over the three kinds the derivation names. Denominator:
    the module lattice's served families — a pinned descriptor (plugin via
    the admitted-device-ref join), the binding document (operator — the
    writer-side family identity fold row 12 records at store time, so the
    execution-doc-schema-id basis is the honest answer the dead basis
    needed), and a stored approval (gateway). Terminal records have no
    content-store emitter (the run row carries them), so the gateway kind's
    served specimen here is the approval family."""
    # plugin: the controller descriptor is an admitted device's descriptor.
    descriptor_sha = hashlib.sha256(
        (FIXTURES / "descriptor-sim-controller.json").read_bytes()
    ).hexdigest()
    _, rest_json = _rest(gateway, "get", f"/v1/documents/{descriptor_sha}", None, OBSERVE)
    origin = rest_json["data"]["origin"]
    assert origin["kind"] == "plugin", origin
    assert origin["basis"] == "admitted-device-ref", origin
    assert origin["document"]["sha256"] == descriptor_sha, origin
    assert set(origin) == {"kind", "basis", "document"}, origin
    mcp_json = _call(gateway.port, "stg_v1_document_get", {"sha256": descriptor_sha}, OBSERVE)
    assert mcp_json == rest_json
    _validate_corpus_output("document_get", rest_json)

    # operator: the binding document (the lattice family; fold row 12 —
    # bootstrap records the validating execution schema's $id at store
    # time, so the execution-doc-schema-id basis fires; a document the
    # writer could not classify keeps the honest fallback).
    _, binding_json = _rest(gateway, "get", f"/v1/documents/{BINDING_SHA}", None, OBSERVE)
    assert binding_json["data"]["origin"]["kind"] == "operator", binding_json
    assert binding_json["data"]["origin"]["basis"] == "execution-doc-schema-id"
    assert "document" not in binding_json["data"]["origin"]
    _validate_corpus_output("document_get", binding_json)

    # gateway: a stored approval record, stored the way production
    # approvals arrive — operator tooling, no schema identity declared
    # (fold row 13: the gateway kind derives from the approval binding
    # shape verify_approval requires, never a hand-written schema_id; the
    # urn:stg:approval self-declaration lane is gone with the suffix).
    # Not the fixture-of-the-bypass pattern (the row-12 clarification's
    # rule): there is no in-tree approval writer to route through (row
    # 13's tree-wide search — a measured fact, not test convenience), and
    # the arm's PASS CONDITION never reads the stored schema_id — delete
    # _is_approval_document and this arm reds on these same stored bytes
    # (the fold's captured RED); a bypass fixture would stay green.
    approval_body = {
        "change_id": "chg-origin-census",
        "expected_generation": 1,
        "approver_principal": "approver-10",
        "policy_version": "1",
    }
    raw = json.dumps(approval_body, sort_keys=True).encode()
    approval_sha = hashlib.sha256(raw).hexdigest()
    gateway.content.put_document(raw, approval_sha, approval_body, "urn:stg:admitted", NOW_ISO)
    _, approval_json = _rest(gateway, "get", f"/v1/documents/{approval_sha}", None, OBSERVE)
    assert approval_json["data"]["origin"]["kind"] == "gateway", approval_json
    assert approval_json["data"]["origin"]["basis"] == "gateway-approval-binding"
    assert "document" not in approval_json["data"]["origin"]
    _validate_corpus_output("document_get", approval_json)


def test_device_envelopes_carry_origin_and_conformance(
    gateway: SimpleNamespace,
) -> None:
    """D2 leg 1 + F4 (issue #450 §3): the device twin and the CON-10 wire
    field, on both envelopes (list and get) and both transports. The twin is
    the constant derivation — every device row IS an admitted descriptor —
    with the ``document`` sub-object omitted (the adjacent ``descriptor``
    field already carries the triple). The conformance object is the Q6
    classification of the stored pin; the parity lattice's devices pin
    0.2.2 (served, conforming) — the non-served classes are pinned at the
    unit seam (test_seam_observe)."""
    expected_origin = {"kind": "plugin", "basis": "admitted-device-ref"}
    expected_conformance = {
        "otdp_version": "0.2.2",
        "status": "served",
        "conformance": "conforming",
        "deprecated": False,
        "acknowledged": False,
    }
    _, rest_json = _rest(
        gateway, "get", f"/v1/benches/{BENCH}/devices?limit=10&cursor=", None, OBSERVE
    )
    devices = rest_json["data"]["items"]
    assert devices, "the lattice must serve devices before this read"
    for device in devices:
        assert device["origin"] == expected_origin, device
        assert device["conformance"] == expected_conformance, device
    mcp_json = _call(
        gateway.port,
        "stg_v1_device_list",
        {"bench_id": BENCH, "limit": 10, "cursor": None},
        OBSERVE,
    )
    assert mcp_json == rest_json
    _validate_corpus_output("device_list", rest_json)

    _, single = _rest(gateway, "get", f"/v1/benches/{BENCH}/devices/{DEVICE}", None, OBSERVE)
    assert single["data"]["origin"] == expected_origin, single
    assert single["data"]["conformance"] == expected_conformance, single
    single_mcp = _call(
        gateway.port,
        "stg_v1_device_get",
        {"bench_id": BENCH, "device_id": DEVICE},
        OBSERVE,
    )
    assert single_mcp == single
    _validate_corpus_output("device_get", single)


def test_run_check_serves_the_binding_document_origin(
    gateway: SimpleNamespace,
) -> None:
    """D2 leg 2 (issue #450 §3-D2): run_check's data carries the origin twin
    of the checked binding document — the same pure derivation as
    document_get, applied to the row the body already fetched. An unstored
    binding has no row to derive from: the optional field is absent (never
    fabricated)."""
    _, rest_json = _rest(
        gateway,
        "post",
        f"/v1/benches/{BENCH}/run-checks",
        {"binding_ref": BINDING_REF},
        CONTROL,
    )
    assert rest_json["ok"], rest_json
    assert rest_json["data"]["origin"] == {
        "kind": "operator",
        "basis": "execution-doc-schema-id",
    }, rest_json
    mcp_json = _call(
        gateway.port,
        "stg_v1_run_check",
        {"bench_id": BENCH, "binding_ref": BINDING_REF},
        CONTROL,
    )
    assert mcp_json == rest_json
    _validate_corpus_output("run_check", rest_json)

    _, missing = _rest(
        gateway,
        "post",
        f"/v1/benches/{BENCH}/run-checks",
        {"binding_ref": {"id": "nope", "version": "1", "sha256": "0" * 64}},
        CONTROL,
    )
    assert missing["ok"], missing
    assert "origin" not in missing["data"], missing


def test_wire_annotations_carry_the_corrected_values(
    gateway: SimpleNamespace,
) -> None:
    """Rows 2 + D4 (issue #450): the served annotation family. Every tool
    carries the closed four-key shape; run_find's contradiction is gone
    (read-only tools never declare destructive); run_check reads; the
    contract-stated idempotent pair (run_cancel, lease_release — §6 prose)
    serves idempotentHint true. Denominator: all 17 served tools."""
    headers = _bearer(OBSERVE)
    status, session = _initialize(gateway.port, headers)
    assert status == 200 and session is not None
    status, body = _post(
        gateway.port,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"Mcp-Session-Id": session, **headers},
    )
    assert status == 200 and body is not None, body
    served = {tool["name"]: tool.get("annotations") for tool in body["result"]["tools"]}
    assert len(served) == 17
    closed_shape = {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
    for name, tool_annotations in served.items():
        assert set(tool_annotations) == closed_shape, (name, tool_annotations)
        if tool_annotations["readOnlyHint"] is True:
            assert tool_annotations["destructiveHint"] is not True, name
    assert served["stg_v1_run_find"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }
    assert served["stg_v1_run_check"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }
    for name in ("stg_v1_run_cancel", "stg_v1_lease_release"):
        assert served[name]["idempotentHint"] is True, (name, served[name])
    # D4's stated boundary: creation is not idempotent, and renew's replay
    # safety is §9 request-layer duplicate suppression, not a tool-effect
    # claim — both stay idempotentHint false.
    for name in ("stg_v1_lease_create", "stg_v1_lease_renew", "stg_v1_run_start"):
        assert served[name]["idempotentHint"] is False, (name, served[name])


def test_wire_descriptions_carry_the_template_family(
    gateway: SimpleNamespace,
) -> None:
    """Row 1b (issue #450 §3.1): the 17 descriptions are the template
    family — every one carries the version-stamped posture sentence naming
    interface 0.1.2, the run family carries acceptance-vs-completion, the
    lease family carries the §6 synchronous-reservation rule (fold row 8:
    leases are synchronous reservations, not runs to poll — the
    acceptance sentence was false guidance there), run_start/run_cancel
    carry the outcome_unknown sentence, and the read family carries the
    observation sentence. The served-vs-vendored equality pin lives in the
    tools/list test above; this arm pins the family itself, so a revert to
    one-liners reds here and in the checker."""
    headers = _bearer(OBSERVE)
    status, session = _initialize(gateway.port, headers)
    assert status == 200 and session is not None
    status, body = _post(
        gateway.port,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"Mcp-Session-Id": session, **headers},
    )
    assert status == 200 and body is not None, body
    descriptions = {tool["name"]: tool["description"] for tool in body["result"]["tools"]}
    assert len(descriptions) == 17
    posture = "Apply interface 0.1.2 authorisation and lifecycle rules."
    for name, description in descriptions.items():
        assert description.endswith(posture), (name, description)
    accept = (
        "Acceptance is not completion; poll run_get (or resolve run_find) to a "
        "terminal state before asserting the result."
    )
    for name in (
        "stg_v1_run_start",
        "stg_v1_run_cancel",
    ):
        assert accept in descriptions[name], name
    for name in (
        "stg_v1_lease_create",
        "stg_v1_lease_renew",
        "stg_v1_lease_release",
    ):
        assert accept not in descriptions[name], name
    assert (
        "synchronous reservation of manual bench authority" in descriptions["stg_v1_lease_create"]
    ), descriptions["stg_v1_lease_create"]
    assert (
        "synchronous, and requires the same authenticated owner"
        in descriptions["stg_v1_lease_renew"]
    ), descriptions["stg_v1_lease_renew"]
    assert "synchronous and idempotent" in descriptions["stg_v1_lease_release"], descriptions[
        "stg_v1_lease_release"
    ]
    outcome = (
        "A terminal run may carry outcome_unknown: the final record is "
        "missing; wait for terminal evidence, never assume passed."
    )
    for name in ("stg_v1_run_start", "stg_v1_run_cancel"):
        assert outcome in descriptions[name], name
    observation = (
        "Observation only: this read never triggers an instrument action or takes ownership."
    )
    for name in (
        "stg_v1_gateway_info",
        "stg_v1_bench_list",
        "stg_v1_bench_get",
        "stg_v1_device_list",
        "stg_v1_device_get",
        "stg_v1_document_get",
        "stg_v1_run_check",
        "stg_v1_run_get",
        "stg_v1_run_find",
        "stg_v1_events_get",
        "stg_v1_evidence_get",
        "stg_v1_artifact_read",
    ):
        assert observation in descriptions[name], name


# --- failure-class parity ------------------------------------------------------

FAILURE_CASES: list[tuple[str, str]] = [
    # code, how the two sides compare (see the assertion block for levels):
    # "full" = the seam produced the identical failure on both transports.
    ("unauthenticated", "transport"),
    ("forbidden", "code"),
    ("not_found", "full"),
    ("conflict", "full"),
    ("policy_denied", "full"),
]


@pytest.mark.parametrize("code,level", FAILURE_CASES)
def test_failure_classes_match_on_both_transports(
    gateway: SimpleNamespace, code: str, level: str
) -> None:
    if code == "unauthenticated":
        # REST: 401 + contract envelope for a MISSING token; MCP: the
        # transport can only reject 401 pre-auth (D6, pinned honestly).
        resp = gateway.client.get("/v1")  # no Authorization header at all
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "unauthenticated"
        status, session = _initialize(gateway.port, {})
        assert status == 401 and session is None  # transport-level reject
        return

    if code == "policy_denied":
        # Issue #696 wave 3: a bench holding an unresolved failed/unknown
        # change refuses a run start identically on REST and MCP — one shared
        # admission seam, one gate, one change_inhibited: message. A fresh
        # request id is never an accepted replay, so the §9 peek does not
        # short-circuit before the gate.
        gateway.store.put_change(
            "chg-parity-inhibit",
            BENCH,
            "trip_reset",
            json.dumps(TARGET_REF),
            _live_generation(gateway),
            "r",
            NOW_ISO,
        )
        gateway.store.set_change_state("chg-parity-inhibit", "failed", ["trip"], NOW_ISO)
        body = {
            "request_id": "req-parity-inhibit",
            "binding_ref": BINDING_REF,
            "expected_generation": _live_generation(gateway),
            "lease_id": None,
        }
        try:
            status, rest_json = _rest(gateway, "post", f"/v1/benches/{BENCH}/runs", body, CONTROL)
            mcp_json = _call(gateway.port, "stg_v1_run_start", {"bench_id": BENCH, **body}, CONTROL)
        finally:
            # Same clean-bench reset the autouse fixture applies before the
            # next test; inline so this test leaves the row in no other test.
            gateway.store.connection.execute(
                "DELETE FROM changes WHERE state IN ('failed', 'unknown')"
            )
        assert status == 403 and rest_json["ok"] is False and mcp_json["ok"] is False
        assert rest_json["error"]["code"] == mcp_json["error"]["code"] == "policy_denied"
        assert rest_json["error"]["message"].startswith("change_inhibited:")
        assert mcp_json["error"]["message"].startswith("change_inhibited:")
        assert _masked_error(rest_json) == _masked_error(mcp_json)
        return

    if code == "forbidden":
        # Insufficient tier on each transport's own surface: observe token on
        # the admin REST route / on the control-tier MCP tool.
        status, rest_json = _rest(gateway, "get", "/v1/admin/changes/none", None, OBSERVE)
        mcp_json = _call(
            gateway.port,
            "stg_v1_run_check",
            {"bench_id": BENCH, "binding_ref": BINDING_REF},
            OBSERVE,
        )
    elif code == "not_found":
        status, rest_json = _rest(gateway, "get", "/v1/benches/nope-bench", None, OBSERVE)
        mcp_json = _call(gateway.port, "stg_v1_bench_get", {"bench_id": "nope-bench"}, OBSERVE)
    else:  # conflict: stale expected_generation, never enqueued
        body = {
            "request_id": "req-parity-conflict",
            "binding_ref": BINDING_REF,
            # Stale on purpose (#280): the literal stays. With it, the 409
            # this arm sees is the generation fence. ``run_start`` compares
            # the presented generation before ``_assert_bench_acceptable``
            # runs ("bench sim-bench is at generation 1, not 999"). The arm
            # does not pin that fence on its own: its request id is not the
            # one the binding document names, so the binding request-id
            # refusal is a second 409 ``conflict`` behind the fence. Measured
            # with a live read in place of the literal: still green, serving
            # "binding document names request_id ...".
            "expected_generation": 999,
            "lease_id": None,
        }
        status, rest_json = _rest(gateway, "post", f"/v1/benches/{BENCH}/runs", body, CONTROL)
        mcp_json = _call(
            gateway.port,
            "stg_v1_run_start",
            {"bench_id": BENCH, **body},
            CONTROL,
        )

    assert status == CATALOG["error_http_status"][code], (code, rest_json)
    assert rest_json["ok"] is False and mcp_json["ok"] is False
    assert rest_json["error"]["code"] == mcp_json["error"]["code"] == code
    assert rest_json["error"]["retry"] == mcp_json["error"]["retry"]
    if level == "full":
        # D14 cheap half (WP09): the id is minted per envelope — the two
        # transports are separate requests, so two distinct mints; every
        # other error field must match exactly.
        assert _masked_error(rest_json) == _masked_error(mcp_json), code
        assert _CORRELATION_ID.match(rest_json["error"]["correlation_id"]), code
        assert _CORRELATION_ID.match(mcp_json["error"]["correlation_id"]), code


def test_invalid_request_required_param_rest_vs_mcp_default(
    gateway: SimpleNamespace,
) -> None:
    """D3 post-D8 pin: REST rejects an absent required param (400
    invalid_request) and a non-integer one; on MCP the fastmcp defaults
    still fire (no dispatch-time ``required`` enforcement), but the seam now
    validates the defaulted payload — the empty-string defaults are
    schema-INVALID, so an omitted required string param surfaces
    ``invalid_request`` on MCP too (the D3 close). The paging defaults
    (``limit=1``, ``cursor=None``) are schema-valid well-formed requests
    and still succeed: the honest residual, pinned as such."""
    status, rest_json = _rest(gateway, "get", "/v1/benches", None, OBSERVE)
    assert status == 400
    assert rest_json["error"]["code"] == "invalid_request"

    status, rest_json = _rest(gateway, "get", "/v1/benches?limit=abc&cursor=", None, OBSERVE)
    assert status == 400
    assert rest_json["error"]["code"] == "invalid_request"

    # REST twin of the MCP defaulted call: omitting required BODY fields is
    # 400 there, so the class agrees across transports for string params.
    status, rest_json = _rest(
        gateway, "post", "/v1/runs/none/cancellations", {"request_id": "req-d3"}, CONTROL
    )
    assert status == 400
    assert rest_json["error"]["code"] == "invalid_request"

    # The close: omitted required string params over MCP now yield the
    # contract invalid_request envelope (empty-string defaults violate the
    # corpus pattern/minLength) — previously this call succeeded.
    mcp_json = _call(gateway.port, "stg_v1_run_cancel", {}, CONTROL)
    assert mcp_json["ok"] is False, mcp_json
    assert mcp_json["error"]["code"] == "invalid_request"

    # The residual: paging defaults are schema-valid, so the call succeeds.
    mcp_json = _call(gateway.port, "stg_v1_bench_list", {}, OBSERVE)
    assert mcp_json["ok"] is True, mcp_json  # limit/cursor defaulted, valid


# --- D8: seam validation parity (spec Decision 2) -----------------------------
#
# Empirical transport boundary (pinned by this suite's RED run, and the
# reason the matrix is split by what can reach the seam):
#
# - REST forwards raw body/path values, so EVERY schema violation reaches
#   the seam and is ``invalid_request`` 400 — pinned for all classes below.
# - MCP dispatch validates arguments against the tool SIGNATURE, not the
#   vendored schema (the D3 root): numeric strings COERCE to the annotated
#   int (``"1"`` -> 1) and string-where-object is rejected by fastmcp with
#   its own non-contract error — neither reaches the seam over MCP. The
#   seam itself rejects both classes (unit suite + REST prove it).
# - Schema violations on plain string params (pattern violations, empty
#   strings) pass signature coercion and DO reach the seam on both
#   transports — the both-transport envelope matrix below.

TYPE_CONFUSION_CASES: dict[str, dict[str, Any]] = {
    # op -> rest (method, path, body), token tier. Every case is
    # shape-invalid per the vendored corpus. Pre-D8 REST behavior (pinned
    # by the RED run): 500 internal_error (AttributeError on the confused
    # binding), 409 conflict (string expected_generation compared
    # unequal), or a 201 with garbage stored (change_submit target_ref).
    #
    # #280: the integer ``expected_generation`` values here are typed-valid
    # FILLERS, not fences — every case is refused at seam validation, before
    # any generation is read, so no order can flip them (7/7 green with the
    # bench generation advanced). They stay literal; ``_live_generation``
    # is for pins that present a fence the gateway compares against.
    "run_start_binding": {
        "rest": (
            "post",
            f"/v1/benches/{BENCH}/runs",
            {
                "request_id": "req-tc-run-start",
                "binding_ref": "not-an-object",
                "expected_generation": 1,
                "lease_id": None,
            },
        ),
        "token": CONTROL,
    },
    "run_check_binding": {
        "rest": (
            "post",
            f"/v1/benches/{BENCH}/run-checks",
            {
                "binding_ref": "not-an-object",
            },
        ),
        "token": CONTROL,
    },
    "run_start_generation": {
        "rest": (
            "post",
            f"/v1/benches/{BENCH}/runs",
            {
                "request_id": "req-tc-generation",
                "binding_ref": BINDING_REF,
                "expected_generation": "1",  # string where the corpus declares integer
                "lease_id": None,
            },
        ),
        "token": CONTROL,
    },
    "lease_create_duration": {
        "rest": (
            "post",
            f"/v1/benches/{BENCH}/leases",
            {
                "request_id": "req-tc-lease-create",
                "expected_generation": 1,
                "duration_ms": "60000",  # string where the corpus declares integer
            },
        ),
        "token": CONTROL,
    },
    "lease_renew_sequence": {
        # "{renew}" resolves to the fixture's live renew lease in-test.
        "rest": (
            "post",
            "/v1/leases/{renew}/renewals",
            {
                "request_id": "req-tc-lease-renew",
                "sequence": "1",  # string where the corpus declares integer
                "duration_ms": 60000,
            },
        ),
        "token": CONTROL,
    },
    "change_submit_target": {
        "rest": (
            "post",
            "/v1/admin/changes",
            {
                "request_id": "req-tc-change-submit",
                "bench_id": BENCH,
                "kind": "trip_reset",
                "target_ref": "not-an-object",
                "expected_generation": 1,
                "reason": "type-confusion pin",
            },
        ),
        "token": ADMIN,  # admin ops are REST-only by catalog (no MCP twin)
    },
    "change_apply_token": {
        # ISC-5 whole-branch pin: the D2 errata's string-typed
        # ``approver_token``, wrong-typed, is ``invalid_request`` at the
        # catalog 400 — seam validation precedes the change lookup, so an
        # unknown change id is fine here.
        "rest": (
            "post",
            "/v1/admin/changes/chg-unknown/apply",
            {
                "request_id": "req-tc-apply-token",
                "expected_generation": 1,
                "approval_ref": {"id": "approval-x", "version": "1", "sha256": "0" * 64},
                "approver_token": 12345,  # integer where the 1.1.1 corpus declares string
            },
        ),
        "token": ADMIN,
    },
}


@pytest.mark.parametrize("op_name", sorted(TYPE_CONFUSION_CASES))
def test_type_confusion_is_invalid_request_at_rest(gateway: SimpleNamespace, op_name: str) -> None:
    """D8 pin (REST carries every class): shape-invalid inputs are the
    contract ``invalid_request`` at the catalog's 400 — replacing the
    presence-only layer where they coerced (409), 500'd, or stored garbage
    (201). The MCP arms of two classes are transport-pre-empted (see
    ``test_mcp_signature_coercion_boundary``); the seam-level rejection is
    proven by the unit validation suite.
    """
    case = TYPE_CONFUSION_CASES[op_name]
    seed = {"renew": gateway.leases["renew"]}
    method, path, body = case["rest"]
    status, rest_json = _rest(
        gateway, method, path.format(**seed), _fill(body, seed), case["token"]
    )
    assert status == CATALOG["error_http_status"]["invalid_request"], (op_name, rest_json)
    assert rest_json["error"]["code"] == "invalid_request", op_name
    assert rest_json["error"]["retry"] == "never"


SCHEMA_VIOLATION_CASES: dict[str, dict[str, Any]] = {
    # Violations on plain string params pass fastmcp's signature coercion
    # and reach the seam on BOTH transports — full envelope parity here.
    # Pre-D8 behavior (RED run): not_found 404 on both.
    #
    # #280: the ``lease_create`` case's ``expected_generation`` is a
    # typed-valid filler against a bench id that never resolves — refused at
    # validation before any generation is read (3/3 green with the bench
    # generation advanced). It stays literal; see TYPE_CONFUSION_CASES.
    "bench_get": {
        "rest": ("get", "/v1/benches/BAD_ID", None),
        "mcp": {"bench_id": "BAD_ID"},  # violates ^[a-z][a-z0-9_.-]*$
        "token": OBSERVE,
    },
    "run_find": {
        "rest": ("get", "/v1/requests/REQ_BAD", None),
        "mcp": {"request_id": "REQ_BAD"},
        "token": CONTROL,
    },
    "lease_create": {
        "rest": (
            "post",
            "/v1/benches/BAD_BENCH/leases",
            {
                "request_id": "req-sv-lease-create",
                "expected_generation": 1,
                "duration_ms": 60000,
            },
        ),
        "mcp": {
            "bench_id": "BAD_BENCH",
            "request_id": "req-sv-lease-create",
            "expected_generation": 1,
            "duration_ms": 60000,
        },
        "token": CONTROL,
    },
}


@pytest.mark.parametrize("op_name", sorted(SCHEMA_VIOLATION_CASES))
def test_schema_violation_is_invalid_request_on_both_transports(
    gateway: SimpleNamespace, op_name: str
) -> None:
    """D8 pin (both transports): a schema violation that reaches the seam
    yields the identical contract failure envelope — same code, same retry
    — with REST at the catalog's 400.
    """
    case = SCHEMA_VIOLATION_CASES[op_name]
    method, path, body = case["rest"]
    status, rest_json = _rest(gateway, method, path, body, case["token"])
    assert status == CATALOG["error_http_status"]["invalid_request"], (op_name, rest_json)
    assert rest_json["error"]["code"] == "invalid_request", op_name
    mcp_json = _call(gateway.port, f"stg_v1_{op_name}", case["mcp"], case["token"])
    assert mcp_json["ok"] is False, (op_name, mcp_json)
    assert mcp_json["error"]["code"] == "invalid_request", op_name
    assert mcp_json["error"]["retry"] == rest_json["error"]["retry"]


def test_mcp_signature_coercion_boundary(gateway: SimpleNamespace) -> None:
    """D8/D3 boundary disclosure (empirical, from this suite's RED run):
    fastmcp validates tool arguments against the SIGNATURE, not the
    vendored schema, so two type-confusion classes never reach the seam
    over MCP. (a) A string-where-object argument is rejected BY FASTMCP —
    an isError result carrying fastmcp's own text, not the contract
    envelope (the call fails; nothing is accepted). (b) A numeric-string
    argument is COERCED to the annotated int — a coerced renewal proceeds
    to its real semantic fence (here: the sequence conflict; on
    run_start/lease_create the RED run showed coerced accepts). The seam
    itself rejects both classes — proven by the unit validation suite and
    the REST arms above. No state is mutated by this probe.
    """
    rejected = _call_result(
        gateway.port,
        "stg_v1_run_check",
        {"bench_id": BENCH, "binding_ref": "not-an-object"},
        CONTROL,
    )
    assert rejected["isError"] is True, rejected
    assert "structuredContent" not in rejected  # not a contract envelope

    coerced = _call(
        gateway.port,
        "stg_v1_lease_renew",
        {
            "lease_id": gateway.leases["renew"],
            "request_id": "req-coerce-renew",
            "sequence": "1",  # coerced to int 1 -> real semantic fence
            "duration_ms": 60000,
        },
        CONTROL,
    )
    assert coerced["ok"] is False, coerced
    assert coerced["error"]["code"] == "conflict"  # sequence fence, no mutation


def test_extra_property_wire_truth_on_both_transports(
    gateway: SimpleNamespace,
) -> None:
    """D8 residual pin — extra-property enforcement is seam-only, and the
    two wires diverge (RED-sanity'd both ways before pinning):

    - REST drops the extra property at the adapter's named-field
      translation (``_field`` extraction), so the request SUCCEEDS with
      the property silently ignored — the normal success envelope at the
      catalog's success status, not ``invalid_request``.
    - MCP rejects an unknown tool argument at dispatch (fastmcp validates
      against the SIGNATURE, which has no ``junk`` param): an isError
      result carrying fastmcp's own text — not the contract envelope, and
      nothing is accepted.
    - The seam itself rejects extra properties (``additionalProperties:
      false``, unit suite); wire-level enforcement on either transport
      needs adapter changes (excluded here by the ruling-4 adapter
      freeze) — registered as the named D8 residual in
      docs/compatibility.md.
    """
    mcp_result = _call_result(
        gateway.port,
        "stg_v1_run_cancel",
        {
            "run_id": gateway.run_id,
            "request_id": "req-extra-mcp",
            "reason": "extra",
            "junk": 1,
        },
        CONTROL,
    )
    assert mcp_result["isError"] is True, mcp_result
    assert "structuredContent" not in mcp_result  # not a contract envelope

    status, rest_json = _rest(
        gateway,
        "post",
        f"/v1/runs/{gateway.run_id}/cancellations",
        {"request_id": "req-extra-rest", "reason": "extra", "junk": 1},
        CONTROL,
    )
    assert status == OPS["run_cancel"]["success_status"], rest_json
    assert rest_json["ok"] is True, rest_json  # extra property silently dropped


def test_payload_too_large_envelope_parity(gateway: SimpleNamespace) -> None:
    """D6 residual closed (D13 batch B): REST enforces ``max_json_bytes``
    (413 pre-parse) and MCP now mirrors the posture — the ceiling fires
    before dispatch over the tool-call arguments (canonically
    re-serialised: MCP arguments arrive parsed, unlike REST's raw bytes)
    and yields the SAME ``payload_too_large`` envelope — code and message
    identical — as an isError result."""
    padding = "x" * (LIMITS["max_json_bytes"] + 1)
    resp = gateway.client.post(
        f"/v1/benches/{BENCH}/run-checks",
        headers=_bearer(ADMIN),
        json={"binding_ref": {"id": padding, "version": "1", "sha256": BINDING_SHA}},
    )
    assert resp.status_code == 413
    rest_error = resp.json()["error"]
    assert rest_error["code"] == "payload_too_large"

    mcp_result = _call_result(
        gateway.port,
        "stg_v1_run_check",
        {
            "bench_id": BENCH,
            "binding_ref": {"id": padding, "version": "1", "sha256": BINDING_SHA},
        },
        ADMIN,
    )
    assert mcp_result.get("isError") is True, mcp_result
    envelope = mcp_result["structuredContent"]
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == rest_error["code"] == "payload_too_large"
    assert envelope["error"]["message"] == rest_error["message"]


def test_internal_error_parity_with_correlation_id(
    gateway: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D13: an unexpected crash under a handler surfaces the contract
    ``internal_error`` envelope on BOTH transports — identical message text
    (one construction site, ``errors.internal_failure``) and a non-empty
    16-hex ``correlation_id`` on each, freshly minted per envelope; the
    crash itself never rides the wire (the closed ``details`` def carries
    no ``exception`` key — the class is logged server-side keyed by the
    correlation_id, pinned in the unit suite)."""

    def boom(
        self: Operations, identity: Any, bench_id: str, binding_ref: dict[str, Any]
    ) -> dict[str, Any]:
        raise RuntimeError("injected internal_error probe")

    monkeypatch.setattr(Operations, "run_check", boom)
    status, rest_json = _rest(
        gateway,
        "post",
        f"/v1/benches/{BENCH}/run-checks",
        {"binding_ref": BINDING_REF},
        CONTROL,
    )
    assert status == 500, rest_json
    rest_error = rest_json["error"]
    assert rest_error["code"] == "internal_error"

    mcp_result = _call_result(
        gateway.port,
        "stg_v1_run_check",
        {"bench_id": BENCH, "binding_ref": BINDING_REF},
        CONTROL,
    )
    assert mcp_result.get("isError") is True, mcp_result
    mcp_error = mcp_result["structuredContent"]["error"]
    assert mcp_error["code"] == rest_error["code"] == "internal_error"
    assert mcp_error["message"] == rest_error["message"]
    assert mcp_error["retry"] == rest_error["retry"] == "never"
    assert (
        mcp_error["details"] == rest_error["details"] == _CLOSED_EMPTY_DETAILS
    )  # the closed details def carries no crash class — diagnostics are logged
    assert _CORRELATION_ID.match(rest_error["correlation_id"])
    assert _CORRELATION_ID.match(mcp_error["correlation_id"])
    # Per-failure mint: the two envelopes are distinct diagnostics events.
    assert rest_error["correlation_id"] != mcp_error["correlation_id"]


def test_expired_token_probe(gateway: SimpleNamespace) -> None:
    """D7 pin: an expired token is 401 ``unauthenticated`` carrying the
    reason string ``expired`` at REST, and the D6 transport-401 collapse
    (no envelope, no session) on MCP."""
    status, rest_json = _rest(gateway, "get", "/v1", None, EXPIRED)
    assert status == 401
    assert rest_json["error"]["code"] == "unauthenticated"
    assert "expired" in rest_json["error"]["message"]
    transport_status, session = _initialize(gateway.port, _bearer(EXPIRED))
    assert transport_status == 401 and session is None  # D6 collapse


def test_wrong_audience_token_probe(gateway: SimpleNamespace) -> None:
    """D7 pin: a token minted for another audience never reaches an stg
    surface — 403 ``forbidden`` at REST (the WP02 map carries audience
    rejections with the 403 semantics, not 401; pinned as the map yields),
    and the same D6 transport-401 collapse on MCP."""
    status, rest_json = _rest(gateway, "get", "/v1", None, FOREIGN_AUDIENCE)
    assert status == 403
    assert rest_json["error"]["code"] == "forbidden"
    assert "wrong_audience" in rest_json["error"]["message"]
    transport_status, session = _initialize(gateway.port, _bearer(FOREIGN_AUDIENCE))
    assert transport_status == 401 and session is None  # D6 collapse


def test_mcp_is_error_flag_on_failure_and_success(gateway: SimpleNamespace) -> None:
    """Final-fix-wave pin (§2/§10): a failure envelope is not a normal tool
    result — the MCP result carries ``isError: true`` with the contract
    envelope as structured content, and a success carries ``isError``
    false. REST expresses the same truth via its HTTP status; the flag is
    the MCP transport's only expression of it."""
    failed = _call_result(
        gateway.port,
        "stg_v1_bench_get",
        {"bench_id": "nope-bench"},
        OBSERVE,
    )
    assert failed["isError"] is True, failed
    failure_envelope = failed["structuredContent"]
    assert failure_envelope["ok"] is False
    assert failure_envelope["error"]["code"] == "not_found"

    succeeded = _call_result(gateway.port, "stg_v1_bench_get", {"bench_id": BENCH}, OBSERVE)
    assert succeeded["isError"] is False, succeeded
    assert succeeded["structuredContent"]["ok"] is True


# --- D4: event evidence wire shape ---------------------------------------------


def test_event_evidence_shape_deviation(gateway: SimpleNamespace) -> None:
    """D4 CLOSED (interface-errata slice): every emitted event — all seven
    kinds — carries the contract's CLOSED ``{id, version, sha256}``
    document ref as evidence (the run's binding document for run-scoped
    kinds, the commissioned bench configuration for lease/bench kinds, the
    change's target package ref for registry kinds), and every served
    event validates against the vendored ``event`` def. Free-form
    operational context left the wire for the gateway log / change_get /
    run projections (§10 excludes it from event payloads by design).

    Runs BEFORE the retention-trim case: the events this asserts over are
    exactly what the trim deletes.
    """
    _, rest_json = _rest(
        gateway, "get", f"/v1/benches/{BENCH}/events?after=&limit=100", None, OBSERVE
    )
    mcp_json = _call(
        gateway.port,
        "stg_v1_events_get",
        {"bench_id": BENCH, "after": None, "limit": 100},
        OBSERVE,
    )
    assert mcp_json == rest_json
    events = rest_json["data"]["events"]
    assert events, "the matrix must have emitted events before this read"
    for event in events:
        assert set(event["evidence"]) == {"id", "version", "sha256"}, event
        _validate_event_def(event)


def test_event_gap_after_retention_trim(gateway: SimpleNamespace) -> None:
    """event_gap on both transports (§7 events paragraph, final-fix-wave
    correction): a valid held cursor the retention window has overtaken is
    refused, never silently truncated. The trim is seeded directly on the
    fixture's store; both adapters then read the same retained stream."""
    stream = f"bench.{BENCH}"
    page = _rest(gateway, "get", f"/v1/benches/{BENCH}/events?after=&limit=1", None, OBSERVE)
    assert page[1]["ok"] is True
    held = page[1]["data"]["cursor"]
    assert held is not None
    gateway.store.trim_stream(stream, 1)  # retention overtakes the held cursor
    status, rest_json = _rest(
        gateway, "get", f"/v1/benches/{BENCH}/events?after={held}&limit=10", None, OBSERVE
    )
    mcp_json = _call(
        gateway.port,
        "stg_v1_events_get",
        {"bench_id": BENCH, "after": held, "limit": 10},
        OBSERVE,
    )
    assert status == 410
    assert rest_json["error"]["code"] == "event_gap"
    # D14 cheap half (WP09): per-envelope mint — mask the id, require a
    # valid mint on each side, every other field identical.
    assert _masked_error(rest_json) == _masked_error(mcp_json)
    assert _CORRELATION_ID.match(rest_json["error"]["correlation_id"])
    assert _CORRELATION_ID.match(mcp_json["error"]["correlation_id"])


# --- §9 isolation (ledger item 7) ----------------------------------------------


def test_cross_principal_request_id_isolation(gateway: SimpleNamespace) -> None:
    """§9 (ledger item 7) over the SEEDED run: discovery is principal-scoped —
    a foreign principal replaying the request id finds nothing on either
    transport; the owning principal's retry returns the same run on both.

    No second run is started here by design: the coordinator's acceptance
    key is the BINDING document's own request id ("run ids are never
    reusable"), so a fresh run_start on the same binding would crash in the
    worker instead of proving anything about §9 — Task 9's matrix replays for
    the same reason. Principal scoping is exactly what run_find proves."""
    owner = _token("parity", {"stg:control"})  # the seeded run's principal
    foreign = _token("parity-b", {"stg:control"})

    status, rest_json = _rest(gateway, "get", f"/v1/requests/{RUN_REQUEST}", None, foreign)
    assert status == 404
    mcp_json = _call(gateway.port, "stg_v1_run_find", {"request_id": RUN_REQUEST}, foreign)
    assert mcp_json["ok"] is False
    # D14 cheap half (WP09): per-envelope mint — mask the id, require a
    # valid mint on each side, every other field identical.
    assert _masked_error(rest_json) == _masked_error(mcp_json)
    assert _CORRELATION_ID.match(rest_json["error"]["correlation_id"])
    assert _CORRELATION_ID.match(mcp_json["error"]["correlation_id"])

    status, rest_json = _rest(gateway, "get", f"/v1/requests/{RUN_REQUEST}", None, owner)
    assert status == 200 and rest_json["data"]["run_id"] == gateway.run_id
    assert _call(gateway.port, "stg_v1_run_find", {"request_id": RUN_REQUEST}, owner) == rest_json


# --- document bytes + chunk digests through both transports --------------------


def test_document_bytes_and_chunk_digests(gateway: SimpleNamespace) -> None:
    raw = (FIXTURES / "run-binding.json").read_bytes()
    _, rest_json = _rest(gateway, "get", f"/v1/documents/{BINDING_SHA}", None, OBSERVE)
    assert base64.b64decode(rest_json["data"]["original_utf8_base64"]) == raw
    mcp_json = _call(gateway.port, "stg_v1_document_get", {"sha256": BINDING_SHA}, OBSERVE)
    assert mcp_json == rest_json
    assert base64.b64decode(mcp_json["data"]["original_utf8_base64"]) == raw

    # Interleaved chunk reads reassemble to the whole-artifact digest; every
    # response's sha256 is the WHOLE artifact's (Task 3 invariant).
    _, whole = _rest(
        gateway,
        "get",
        f"/v1/artifacts/{gateway.artifact_id}/chunks?offset=0&length=64",
        None,
        OBSERVE,
    )
    whole_sha = whole["data"]["sha256"]
    assert whole["data"]["total_bytes"] == len(ARTIFACT_BYTES)
    assert whole["data"]["eof"] is True
    reassembled = b""
    for offset, via_mcp in ((0, False), (7, True), (14, False)):
        if via_mcp:
            chunk = _call(
                gateway.port,
                "stg_v1_artifact_read",
                {"artifact_id": gateway.artifact_id, "offset": offset, "length": 7},
                OBSERVE,
            )["data"]
        else:
            chunk = _rest(
                gateway,
                "get",
                f"/v1/artifacts/{gateway.artifact_id}/chunks?offset={offset}&length=7",
                None,
                OBSERVE,
            )[1]["data"]
        assert chunk["sha256"] == whole_sha
        assert chunk["bytes"] == min(7, len(ARTIFACT_BYTES) - offset)
        reassembled += base64.b64decode(chunk["base64"])
    assert reassembled == ARTIFACT_BYTES
    assert hashlib.sha256(reassembled).hexdigest() == whole_sha


def test_negative_offset_serves_head_bytes_on_both_transports(
    gateway: SimpleNamespace,
) -> None:
    """Final-fix-wave parity edge: a negative artifact offset is floored at
    0 BY THE SEAM (operations.artifact_read), so both adapters serve the
    head bytes by construction — REST's own clamp is now redundant defense,
    and MCP (which passed negatives into Python slicing) no longer serves
    wrong-window bytes from the tail."""
    _, rest_json = _rest(
        gateway,
        "get",
        f"/v1/artifacts/{gateway.artifact_id}/chunks?offset=-5&length=64",
        None,
        OBSERVE,
    )
    mcp_json = _call(
        gateway.port,
        "stg_v1_artifact_read",
        {"artifact_id": gateway.artifact_id, "offset": -5, "length": 64},
        OBSERVE,
    )
    assert rest_json["ok"] is True and mcp_json["ok"] is True
    assert mcp_json["data"] == rest_json["data"]
    head = rest_json["data"]
    assert head["offset"] == 0  # floored, not sliced from the tail
    assert head["bytes"] == len(ARTIFACT_BYTES)
    assert head["eof"] is True
    assert base64.b64decode(head["base64"]) == ARTIFACT_BYTES  # the HEAD bytes


# --- admin pins (D2 + stored-generation fence + not_ready) ---------------------


def test_artifact_offset_letter_beyond_size_fails_at_size_serves_empty(
    gateway: SimpleNamespace,
) -> None:
    """D11 closed (WP08 Task 5, ALIGNED to the contract §8 letter): "At EOF
    an offset equal to size yields zero bytes; offsets beyond size fail."
    At-size is the pinned zero-byte eof chunk on both transports; beyond-size
    is ``invalid_request`` on both — the seam is the single construction
    site, so the failure envelopes are identical by construction and are
    compared end to end here."""
    size = len(ARTIFACT_BYTES)
    status, rest_json = _rest(
        gateway,
        "get",
        f"/v1/artifacts/{gateway.artifact_id}/chunks?offset={size}&length=64",
        None,
        OBSERVE,
    )
    assert status == 200, rest_json
    assert rest_json["data"]["bytes"] == 0
    assert rest_json["data"]["eof"] is True
    mcp_json = _call(
        gateway.port,
        "stg_v1_artifact_read",
        {"artifact_id": gateway.artifact_id, "offset": size, "length": 64},
        OBSERVE,
    )
    assert mcp_json["data"] == rest_json["data"]

    status, rest_json = _rest(
        gateway,
        "get",
        f"/v1/artifacts/{gateway.artifact_id}/chunks?offset={size + 1}&length=64",
        None,
        OBSERVE,
    )
    assert status == 400, rest_json
    assert rest_json["error"]["code"] == "invalid_request"
    mcp_json = _call(
        gateway.port,
        "stg_v1_artifact_read",
        {"artifact_id": gateway.artifact_id, "offset": size + 1, "length": 64},
        OBSERVE,
    )
    assert mcp_json["ok"] is False, mcp_json
    assert mcp_json["error"]["code"] == rest_json["error"]["code"]
    assert mcp_json["error"]["message"] == rest_json["error"]["message"]


def test_change_apply_approver_token_end_to_end(gateway: SimpleNamespace) -> None:
    """D2 errata pin (REST-only surface): the interface/0.1.0 body schema
    admits the optional ``approver_token`` the adapter forwards — the body
    WITH the token is seam-validated against the amended corpus (apply
    succeeds end-to-end); a corpus-literal body without it stays valid and
    fails closed at approval verification.

    Load-bearing under one order only (#280): each change reads the live
    generation for its submission, its apply and its approval binding — the
    successful apply is fenced against the bench's CURRENT generation.
    Measured with the literal restored: red under the generation-advanced
    arm alone (a real apply to the bench before the body; 409 at the
    success leg). Green alone, in module order, in a flipped module order
    and in 5 sharded orders. This pin's success leg is the only apply in the
    module that advances the bench; it now runs FIRST because issue #696 makes
    a prior ``failed`` sibling inhibit a later apply on the same bench. Both
    legs read the live generation fresh, so no order puts a stale apply before
    an advancing one. With the read, every one of those orders is green, and
    reader sabotage (live + 1) reds it. The red-then-green proof exists for
    that arm and for no other order run. The second read is fresh: the pin
    assumes nothing about whether a refused apply moves the generation."""
    gen = _live_generation(gateway)
    ok = gateway.client.post(
        "/v1/admin/changes",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-apply-ok",
            "bench_id": BENCH,
            "kind": "trip_reset",
            "target_ref": TARGET_REF,
            "expected_generation": gen,
            "reason": "pin: apply with detached approver token",
        },
    )
    assert ok.status_code == 201, ok.text
    applied_change = ok.json()["data"]["change_id"]
    applied = gateway.client.post(
        f"/v1/admin/changes/{applied_change}/apply",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-apply-ok-apply",
            "expected_generation": gen,
            "approval_ref": _store_approval(gateway.content, applied_change, gen),
            "approver_token": APPROVER_TOKEN,
        },
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["data"]["state"] == "applied"

    # Issue #696: run the fail-closed leg SECOND — its refusal records a
    # ``failed`` change that would (correctly) inhibit a later sibling apply
    # on this bench, so the success leg must come first. Both legs read the
    # live generation fresh (#280), so this order keeps the pin order-safe.
    gen = _live_generation(gateway)
    submitted = gateway.client.post(
        "/v1/admin/changes",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-notoken",
            "bench_id": BENCH,
            "kind": "trip_reset",
            "target_ref": TARGET_REF,
            "expected_generation": gen,
            "reason": "pin: fail closed without approver token",
        },
    )
    assert submitted.status_code == 201, submitted.text
    change_id = submitted.json()["data"]["change_id"]

    denied = gateway.client.post(
        f"/v1/admin/changes/{change_id}/apply",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-notoken-apply",
            "expected_generation": gen,
            "approval_ref": _store_approval(gateway.content, change_id, gen),
        },
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == "forbidden"
    assert "missing_token" in denied.json()["error"]["message"]
    _, failed = _rest(gateway, "get", f"/v1/admin/changes/{change_id}", None, ADMIN)
    assert failed["data"]["state"] == "failed"


def test_change_apply_stored_generation_fence(gateway: SimpleNamespace) -> None:
    """Ledger item 5: right token, wrong stored generation — the change record
    was proposed at generation 2; apply presenting 3 (with a matching approval
    binding) is a conflict and records ``failed``, not a silent apply.

    #280: both literals stay — a stale generation is the thing under test
    here, and the stored fence fires before the live one, so the pin holds
    in any order (green alone, and with the bench generation advanced)."""
    submitted = gateway.client.post(
        "/v1/admin/changes",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-stale",
            "bench_id": BENCH,
            "kind": "trip_reset",
            "target_ref": TARGET_REF,
            "expected_generation": 2,  # stored generation (post first apply)
            "reason": "pin: stored-generation fence",
        },
    )
    assert submitted.status_code == 201, submitted.text
    change_id = submitted.json()["data"]["change_id"]
    conflicted = gateway.client.post(
        f"/v1/admin/changes/{change_id}/apply",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-stale-apply",
            "expected_generation": 3,  # approval binds 3 so verification passes
            "approval_ref": _store_approval(gateway.content, change_id, 3),
            "approver_token": APPROVER_TOKEN,
        },
    )
    assert conflicted.status_code == 409, conflicted.text
    assert conflicted.json()["error"]["code"] == "conflict"
    assert "proposed at generation 2" in conflicted.json()["error"]["message"]
    _, record = _rest(gateway, "get", f"/v1/admin/changes/{change_id}", None, ADMIN)
    assert record["data"]["state"] == "failed"
    assert record["data"]["reasons"]


def test_change_apply_unknown_outcome_advertises_retry_never(
    gateway: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D13 retry honesty: an undecided apply crash records ``unknown`` and
    surfaces ``unavailable`` — but re-entering ``change_apply`` on an
    unknown change is the two-phase ``conflict`` (the state is no longer
    proposed), so the envelope must NOT advertise ``retry: same_request``.
    The truthful value is ``never`` (contract §10: reconciliation, not
    re-entry) — and the pinned re-entry below proves the advertised
    conflict is real, which is exactly why same_request lied."""
    gen = _live_generation(gateway)
    submitted = gateway.client.post(
        "/v1/admin/changes",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-retry-honesty",
            "bench_id": BENCH,
            "kind": "trip_reset",
            "target_ref": TARGET_REF,
            "expected_generation": gen,
            "reason": "pin: unknown-outcome apply advertises retry never",
        },
    )
    assert submitted.status_code == 201, submitted.text
    change_id = submitted.json()["data"]["change_id"]
    apply_body = {
        "request_id": "req-pin-retry-honesty-apply",
        "expected_generation": gen,
        "approval_ref": _store_approval(gateway.content, change_id, gen),
        "approver_token": APPROVER_TOKEN,
    }

    def boom(self: Operations, change: dict[str, Any], request_id: str, now: str) -> None:
        raise RuntimeError("injected apply crash")

    monkeypatch.setattr(Operations, "_dispatch_change", boom)
    crashed = gateway.client.post(
        f"/v1/admin/changes/{change_id}/apply",
        headers=_bearer(ADMIN),
        json=apply_body,
    )
    assert crashed.status_code == 503, crashed.text
    assert crashed.json()["error"]["code"] == "unavailable"
    assert crashed.json()["error"]["retry"] == "never"
    _, record = _rest(gateway, "get", f"/v1/admin/changes/{change_id}", None, ADMIN)
    assert record["data"]["state"] == "unknown"

    # The advertised re-entry semantics are real: the same-key apply now
    # conflicts on the unknown state (the terminal record itself stays
    # unknown — a re-apply attempt never rewrites it) — the exact refusal
    # ``same_request`` would have misled the client into.
    monkeypatch.undo()
    reentry = gateway.client.post(
        f"/v1/admin/changes/{change_id}/apply",
        headers=_bearer(ADMIN),
        json=apply_body,
    )
    assert reentry.status_code == 409, reentry.text
    assert reentry.json()["error"]["code"] == "conflict"


def test_not_ready_configuration_activation_under_live_lease(
    gateway: SimpleNamespace,
) -> None:
    """not_ready pin (REST-only admin surface): the idle boundary refuses a
    configuration_activation while the renew-parity lease is still live.

    Self-sufficient (order-independent under xdist sharding): the bench
    generation is READ live rather than assumed — an earlier test's apply may
    or may not have advanced it before this test runs on any worker."""
    gen = _live_generation(gateway)
    submitted = gateway.client.post(
        "/v1/admin/changes",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-notready",
            "bench_id": BENCH,
            "kind": "configuration_activation",
            "target_ref": TARGET_REF,
            "expected_generation": gen,
            "reason": "pin: activation under live lease",
        },
    )
    assert submitted.status_code == 201, submitted.text
    change_id = submitted.json()["data"]["change_id"]
    refused = gateway.client.post(
        f"/v1/admin/changes/{change_id}/apply",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-notready-apply",
            "expected_generation": gen,
            "approval_ref": _store_approval(gateway.content, change_id, gen),
            "approver_token": APPROVER_TOKEN,
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "not_ready"
    assert "live lease" in refused.json()["error"]["message"]
    _, record = _rest(gateway, "get", f"/v1/admin/changes/{change_id}", None, ADMIN)
    assert record["data"]["state"] == "failed"


def test_approver_token_requires_gateway_admin_audience(
    gateway: SimpleNamespace,
) -> None:
    """D7 twist on the D2 flow: an stg-audience admin token as
    ``approver_token`` fails closed 403 — approval authentication validates
    against the detached ``gateway-admin`` audience, so gateway scope alone
    authorizes nothing; the change records ``failed``.

    Inert for the generation (#280): this pin goes red under neither arm.
    Measured with its literal restored: green in all 11 orders run, the
    generation-advanced arm included. Measured with ``_live_generation``
    returning live + 1: green. ``change_apply`` authenticates the approver
    BEFORE either generation fence, so the 403 is decided before any
    generation is compared. The read stays for its inputs only and claims
    no kill: the literal assumed an earlier test's apply had advanced the
    bench, and the read binds the approval at the bench's actual generation
    in every order."""
    gen = _live_generation(gateway)
    submitted = gateway.client.post(
        "/v1/admin/changes",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-approver-audience",
            "bench_id": BENCH,
            "kind": "trip_reset",
            "target_ref": TARGET_REF,
            "expected_generation": gen,
            "reason": "pin: approver token must be gateway-admin audience",
        },
    )
    assert submitted.status_code == 201, submitted.text
    change_id = submitted.json()["data"]["change_id"]
    refused = gateway.client.post(
        f"/v1/admin/changes/{change_id}/apply",
        headers=_bearer(ADMIN),
        json={
            "request_id": "req-pin-approver-audience-apply",
            "expected_generation": gen,
            "approval_ref": _store_approval(gateway.content, change_id, gen),
            "approver_token": ADMIN,  # stg audience + admin scope: not an approver
        },
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "forbidden"
    assert "wrong_audience" in refused.json()["error"]["message"]
    _, record = _rest(gateway, "get", f"/v1/admin/changes/{change_id}", None, ADMIN)
    assert record["data"]["state"] == "failed"
