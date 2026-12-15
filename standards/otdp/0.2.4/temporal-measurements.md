# OTDP replayable temporal measurements 0.2.4

Status: Accepted for standards drafting by Stephen Eaton (Orca item 26). Standard adoption remains with the standards governor.

## Context

BenchWeave #423 covers PRD 11 §10 row 4 and §8 Q8. The I4a HTML report triggered standards review by persisting host-computed statistics as report evidence. SDK PR #133 merged at 24c76fb. In that revision, analysis.py:region_stats uses an inclusive window and excludes missing or non-finite samples, and report.py:_stats_table labels the definition and denominators. OTDP 0.2.4 measurement-model.md §8 already defines descriptor-derived variables and supplies the arithmetic precedent.

## Decision and contracts

1. Require a qualified definition ID and immutable version for procedure assertions, recorded evidence, gateway-computed measurements and any structured REST/MCP result representing a measurement. An evidence record carries ordered operand references (capture identity, digest, variable and axis identity), explicit parameters, window endpoints and inclusion, time units and clock domain, output quantity/unit, valid and excluded counts and result status. Bind the digest to the samples and metadata needed for replay. If inputs cannot be resolved or verified, record replay unavailable with a reason.
2. Use semantic conformance. The corpus defines the input population, null and non-finite handling, denominator, empty-window status, output quantity/unit and per-operator comparison tolerance. Status and counts compare exactly. The initial operator set is windowed count, min, max, mean and RMS, with null results for empty numeric aggregates. Cross-clock operations require a separately defined alignment rule. Defer edge timing, integration and power operators.
3. Publish built-in definitions in the corpus. Persist user expressions as immutable, versioned analysis records referenced by evidence. Support numeric literals, operand references and allowlisted arithmetic and temporal calls. Admit only typed expressions with compatible units and resolved references. Bound expression size, depth, sample count and evaluation cost. Give evaluation no ambient I/O or code execution. Distinguish invalid definitions, exceeded limits and undefined numeric results from valid results.
4. REST and MCP apply the same classification to structured processed observations. Existing report rendering can remain a presentation surface. When the adopted standard lands, record the Q8 sunset in PRD 11 and document how affected plugin emitters migrate and how readers identify legacy evidence.

## Options considered

Host-local reports minimize initial changes and leave evidence tied to SDK behavior. Semantic conformance allows independent replay at bounded cost and is accepted. Byte-identical output requires a canonical result encoding and an exact numeric execution contract.

## Consequences and rollback

Keep historical benchweave-analysis/1 reports, raw captures, and existing descriptor-derived semantics readable. Keep historical records attributed to the original definition. If rollout fails, stop new conforming emissions while retaining the definitions and readers needed for evidence already emitted. No new dependency is proposed.

## Standards drafting tasks and proof

- S1, measurement model and evidence schema in the governor-selected next standards version. Covers AC-1/2. Common fixtures cover endpoint inclusion, missing samples, empty windows, digest mismatch and numeric tolerance. Two independent evaluators must agree on fixture outcomes.
- S2, expression admission section and example records. Depends on S1, parallel with S3. Covers AC-3. Fixtures admit bounded arithmetic and reject incompatible units, unresolved operands and exceeded limits.
- S3, REST and MCP classification text and examples in their binding documents. Depends on S1, parallel with S2. Covers AC-4. Equivalent structured observations must receive the same classification.
- S4, PRD 11 §8 Q8 and §10 row 4 plus migration documentation. Depends on adoption of S1–S3. Covers AC-5. Verify the sunset cites the adopted version and the migration examples retain legacy identity.

