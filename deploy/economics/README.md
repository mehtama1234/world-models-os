# Measured cost per certified decision

## Offline reconciliation tool

`python3 deploy/economics/reconcile.py deploy/economics/fixtures/synthetic-complete.json`
validates a normalized record and emits a deterministic JSON report. The input
contract is illustrated by the fixture; its amounts and receipt IDs are invented
and the resulting rate is **not** evidence about WorldOS economics. Use the
template as a starting point, replace every fixture value with source-backed
operator records, and retain source exports under the deployment's governed
evidence controls. Do not commit bills or customer records to this repository.

The CLI reads at most 5 MiB from one regular, non-symlink file descriptor and rejects duplicate keys and non-standard JSON constants. `--output` creates a deterministic mode-0600 report atomically and refuses to overwrite an existing path. Invalid, oversized, symlinked, or non-regular inputs return `INVALID`; they do not produce a cost metric. These checks protect local file handling only and do not authenticate the records or their sources.

Set `evidence_mode` to `OPERATOR_EVIDENCE` only for operator-supplied records, or `SYNTHETIC_FIXTURE` for examples. Complete synthetic records are labeled `SYNTHETIC_EXAMPLE` in the report and cannot be confused with a measurement. The tool requires actual-cost source references and SHA-256 fields, UTC periods
inside the frozen measurement window, USD-normalized amounts with source currency, FX rate/date when applicable, and tax/discount treatment, an explicit
allocation rule, complete cost and attempt inventories, and a complete receipt
inventory. It counts only unique `ISSUED` receipts explicitly marked as
independently scope-verified and bound to the frozen policy, site, task, verified
setup identity, and SHA-256-pinned evidence. The flag records operator-provided
verification; the tool cannot independently prove the evidence chain or verify
hashes against source bytes. Ineligible receipts are listed with reasons.

Missing inputs produce `UNKNOWN` and a null metric. Structurally malformed or
duplicated IDs produce `INVALID` and exit code 2. A complete record produces
`READY_FOR_REVIEW`; it is still not an independently reviewed or authenticated
measurement. The report hash makes identical normalized inputs reproducible,
but is not a digital signature. All work outcomes are tallied, and all actual
operational cost records belong in the numerator regardless of outcome.

This procedure defines the operational metric; it does not provide billing data or establish any observed cost. Until a deployment completes this record with provider/edge meters and reconciled issuance artifacts, WorldOS must report cost per certified decision as `UNKNOWN`. A worker's declared per-call estimate and route receipt estimate are not billed cost.

## Metric contract

For one frozen measurement window and deployment scope:

`cost_per_1000_certified_decisions = 1000 * attributable_operational_cost_usd / unique_issued_passport_count`

Count one certified decision for each unique `ISSUED` passport artifact whose immutable input or verified content-addressed parent chain binds the exact policy revision, site, task stratum, partner-verified setup identity, and eligible evidence chain. Count each passport artifact ID once in the window; a held/blocked passport, an unissued candidate, a route receipt, a completed trial, or a repeated read of the same artifact is not an issued decision. Deduplicate with immutable artifact IDs, not display labels.

An `ISSUED` field alone is insufficient. Passport artifacts now bind declared site/task strata, scenario, setup parameters, and an optional setup reference into their content hash. The response explicitly labels this `DECLARED_ONLY_NOT_PHYSICALLY_VERIFIED`. Kernel setup-shift parameters and caller-supplied setup references are not a partner-verified physical setup identity or source-byte/consent receipts. Do not count these artifacts in an operational cost denominator unless a separate verified evidence chain binds all required scope fields and physical evidence. If no artifact qualifies, keep the denominator and metric `UNKNOWN` and report the excluded artifacts and missing scope links.

The numerator includes actual attributable operational cost for the full evaluation window, including work that ended in `HOLD`, `BLOCKED`, `NOT_RUN`, failure, or an unissued passport. Include target hardware time, operator/site time when billed, inference and worker services, cloud compute, storage, network/egress, monitoring, and allocated shared platform services. Freeze the allocation rule for shared costs before the window. Exclude research and product-development spending only when the exclusion is declared before measurement; list every excluded category and amount separately. Never omit failed attempts to make issued decisions appear cheaper.

Use source billing exports, invoices, or trusted device/provider meters and record their currency, tax/discount treatment, usage period, and conversion rate/date. Do not substitute model-reported latency, declared cost, list prices, synthetic lab costs, or an estimated route total. If any material cost source or allocation is missing, report `UNKNOWN` and show the missing inputs. If the issued-passport denominator is zero, report `UNKNOWN`, retain the total cost and zero-issuance count, and do not divide by zero.

## Freeze before measurement

Record the following before collecting window data:

- Measurement ID, deployment and exact source/image digests, environment, UTC start/end, sites and task strata.
- Frozen policy/checkpoint revisions, hardware/setup, workload and sample frame, planned concurrency/rate, and decision rules.
- The technical definition of eligible issued passport artifacts and how artifact IDs map to site/task/policy scope.
- How the immutable evidence chain binds exact site, task stratum, policy revision, partner-verified setup identity, and physical evidence; mark unbound artifacts ineligible.
- Billing accounts/meters, invoice window, cost categories, shared-cost allocation rule, currency conversion, and exclusions.
- Owners for service telemetry, billing exports, artifact reconciliation, independent review, and retention.

Keep this measurement separate from target-device latency acceptance: record p50/p95/p99 end-to-end duration, queueing, errors, and safety interventions from deployment telemetry over the same frozen window. Missing target-device or billing telemetry remains `UNKNOWN`.

## Reconcile after measurement

1. Export raw provider bills/meters and gateway/device telemetry for the frozen UTC window. Preserve source versions and checksums in the deployment's governed evidence store.
2. Reconcile costs by category and allocation rule. Explain credits, shared services, missing periods, and any manual adjustment with reviewer and evidence references.
3. Enumerate candidate evaluations, retries, failures, holds, blocked/not-run outcomes, and all passport artifacts in scope. Verify each issued passport ID, scope, and evidence-chain result; count unique issued IDs only.
4. Compute the formula and report the numerator, denominator, intermediate category totals, and excluded categories. A zero denominator or incomplete numerator produces `UNKNOWN`.
5. Report the distribution across site/task strata and any scope limitation. A pooled figure must not conceal cost or outcome differences at an individual site.
6. Have an independent reviewer reproduce the totals from the retained source exports and immutable artifact IDs. A green CI run or the worker gateway's declared estimates is not this review.

## Acceptance record

Store this record and source references in the deployment's governed system. Do not copy credentials, personal data, invoices containing unrelated account details, or customer data into source control.

| Field | Initial state |
| --- | --- |
| Measurement ID, UTC window, deployment/image and scope | `NOT_RUN` |
| Frozen workload, policy/checkpoint revisions, hardware/setup, sites/strata | `NOT_RUN` |
| Billing exports/meters and their versions, currencies, tax/discount treatment | `NOT_RUN` |
| Cost categories, actual amount by source, and shared-cost allocation | `NOT_RUN` |
| Excluded categories, amounts, and predeclared justification | `NOT_RUN` |
| Candidate, retry, failed, held, blocked, and not-run counts | `NOT_RUN` |
| Unique issued passport IDs, scope, and evidence-chain references | `NOT_RUN` |
| Verified site/task/policy/setup binding for each counted passport | `NOT_RUN` |
| Attributable operational cost numerator | `UNKNOWN` |
| Issued-passport denominator | `UNKNOWN` |
| Cost per 1,000 certified decisions | `UNKNOWN` |
| End-to-end latency percentiles, queueing, errors, safety interventions | `UNKNOWN` |
| Independent reviewer, reproduction result, deviations, and owner | `NOT_RUN` |

The metric applies only to this deployment, window, workload, and issuance rule. It is not a savings claim, field-success rate, or general market estimate. Vision and research claims remain `draft_awaiting_meaning_review` with `claims_allowed=false` until a qualified human completes Meaning Review in the governed source.
