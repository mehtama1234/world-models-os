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

## Build and review a byte-bound evidence packet

For an operator measurement, keep the normalized input and original billing/passport source files in the deployment's governed evidence store. Do not put invoices, customer records, or credentials in this repository. Copy `source-manifest.template.json` into that store and add one entry for each unique `source_ref` and digest pair in `cost_records`, `receipts`, and `latency_records`, plus any `allocation_basis_ref` on shared cost rows. Paths are relative to the evidence root. The builder checks that the files are regular, do not traverse symlinks, match the hashes declared in the measurement, and exactly cover its source references. Each cost source must also be represented by bounded `worldos-cost-lines-v1` JSON (`schema_version: 1`, `line_items` with unique line ID, category, billed currency, amount, and exact UTC period). A line amount may be negative for a credit, but the summed total must be non-negative. Set `allocation_mode` to `DIRECT` for a direct cost; it must not include allocation-basis fields, and the full source total is compared. For a shared cost, set `allocation_mode` to `SHARED`, add `allocation_basis_ref` and `allocation_basis_sha256` to the normalized row, and stage the referenced `worldos-cost-allocation-v1` JSON. The [allocation template](cost-allocation-basis.template.json) shows the required measurement ID, cost source reference, exact period, method, unit, description, and integer numerator/denominator. The builder and verifier recompute `source total × FX rate × numerator/denominator` and compare the rounded USD result to `amount_usd`; category, currency, and period must match. The allocation artifact makes the operator's basis reproducible and reviewable, but its quantities and method remain unverified assertions. Preserve the original export and allocation support in governed storage. The structural comparison does not prove that exports came from providers, are complete, or apply tax and discounts correctly; an independent reviewer still checks those claims.

Build the deterministic packet, reconciliation report, and reviewer assertion template. All outputs are private mode `0600` and existing paths are refused:

```sh
python3 deploy/economics/verify_packet.py build \
  /secure/worldos/economics/measurement.json \
  /secure/worldos/economics/source-manifest.json \
  --evidence-root /secure/worldos/economics/source-files \
  --preparer-principal costs-preparer \
  --packet-out /secure/worldos/economics/packet.json \
  --report-out /secure/worldos/economics/reconciliation.json \
  --review-assertion-template-out /secure/worldos/economics/review-assertion.json
```

The preparer signs the exact packet bytes with the `worldos-economics-packet-v1` namespace. A reviewer receives the packet, normalized input, reconciliation report, and source exports through governed channels, checks every total and scope link, fills the assertion template with reproduction notes and deviations, and signs it with the separate `worldos-economics-review-v1` namespace. Use distinct principals, public keys, and separately governed `allowed_signers` files. The verifier checks different principals and different signing-key fingerprints, as well as the exact SHA-256 pins of both signer policies.

```sh
ssh-keygen -Y sign -f /secure/worldos/economics/preparer-key \
  -n worldos-economics-packet-v1 /secure/worldos/economics/packet.json
ssh-keygen -Y sign -f /secure/worldos/economics/reviewer-key \
  -n worldos-economics-review-v1 /secure/worldos/economics/review-assertion.json
```

Use review outcome `ACCEPT` only when reconciliation status is `READY_FOR_REVIEW`; use `ACKNOWLEDGE_UNKNOWN` for an incomplete measurement, `ACKNOWLEDGE_SYNTHETIC` for a synthetic fixture, and `REJECT` for any status. An `ACCEPT` records a signed review assertion over the packet; it does not issue a certified economic result. When `latency_records` are included, the same signed report also binds their source hashes, frozen scope, and recomputed percentiles; `latency_status` remains separate from cost status.

```sh
python3 deploy/economics/verify_packet.py verify \
  /secure/worldos/economics/packet.json \
  /secure/worldos/economics/measurement.json \
  --evidence-root /secure/worldos/economics/source-files \
  --packet-signature /secure/worldos/economics/packet.json.sig \
  --preparer-allowed-signers /secure/worldos/economics/preparer-allowed-signers \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --review-assertion /secure/worldos/economics/review-assertion.json \
  --review-signature /secure/worldos/economics/review-assertion.json.sig \
  --reviewer-allowed-signers /secure/worldos/economics/reviewer-allowed-signers \
  --reviewer-allowed-signers-sha256 REVIEWER_POLICY_SHA256 \
  --report-out /secure/worldos/economics/packet-verification.json
```

The verification report binds the input bytes, deterministic reconciliation output, source exports, packet signature, review assertion, and both policy pins. It always sets source authenticity, reviewer identity, reviewer qualification, independent economic verification, and off-host retention to `false`. OpenSSH signatures establish key possession and byte binding only. The reviewer is an operator-declared principal; separate keys do not prove different people, qualification, or freedom from conflicts. An incomplete or synthetic record stays `UNKNOWN` or `SYNTHETIC_EXAMPLE`, respectively.

## Export and restore a portable evidence bundle

The packet references source paths relative to the governed evidence root. Export a self-contained archive only into a private directory that is part of the approved evidence store. It includes the exact measurement, source files, signed packet, both signer policies and signatures, review assertion, deterministic reconciliation, verification report, and a SHA-256 member manifest. The archive uses fixed ZIP metadata, stores files without compression, has mode `0600`, and refuses overwrite.

```sh
python3 deploy/economics/evidence_bundle.py export \
  --packet /secure/worldos/economics/packet.json \
  --measurement /secure/worldos/economics/measurement.json \
  --evidence-root /secure/worldos/economics/source-files \
  --packet-signature /secure/worldos/economics/packet.json.sig \
  --preparer-allowed-signers /secure/worldos/economics/preparer-allowed-signers \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --review-assertion /secure/worldos/economics/review-assertion.json \
  --review-signature /secure/worldos/economics/review-assertion.json.sig \
  --reviewer-allowed-signers /secure/worldos/economics/reviewer-allowed-signers \
  --reviewer-allowed-signers-sha256 REVIEWER_POLICY_SHA256 \
  --output /secure/worldos/economics/portable-evidence.zip
```

After moving the archive through governed storage, verify the retrieved bytes with the **out-of-band** SHA-256 pins for the preparer and reviewer policies. The archive carries the policy files and their recorded hashes, but its contents cannot establish that those keys or policies are trusted. The verifier rejects duplicate, missing, unexpected, traversal, symlink, compressed, oversized, or digest-mismatched members; it extracts the bytes into a temporary private directory and reruns the packet verifier. Its report always leaves off-host retention false. Save the printed archive digest and verification report alongside any separately governed storage receipt.

```sh
python3 deploy/economics/evidence_bundle.py verify \
  --bundle /secure/worldos/economics/portable-evidence.zip \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 REVIEWER_POLICY_SHA256 \
  --report-out /secure/worldos/economics/bundle-verification.json
```

## Record operator-managed retention and restore evidence

`retention.py` prepares a mode-0600 schema-v2 `NOT_RUN` record bound to the verified archive's digest, size, packet, measurement status, and review outcome. After storing the archive, the operator can fill the operator principal, object version, encryption/versioning/retention declarations, access-policy reference, restore interval, retrieved archive digest, and three local capture references (`provider_object_capture`, `access_policy_capture`, and `restore_capture`). Keep those capture files and the record in a private mode-0700 directory. Capture paths are opened relative to one pinned evidence-root descriptor; parent and file symlinks, non-regular files, permissive modes, oversize files, and mutation during capture are rejected. This workflow verifies exact local bytes and the declared retention window; it never queries the storage provider and cannot authenticate the operator's assertions.

```sh
python3 deploy/economics/retention.py init \
  --bundle /secure/worldos/economics/portable-evidence.zip \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 REVIEWER_POLICY_SHA256 \
  --record-out /secure/worldos/economics/retention-record.json

python3 deploy/economics/retention.py verify \
  --bundle /secure/worldos/economics/portable-evidence.zip \
  --restored-bundle /secure/worldos/economics/retrieved/portable-evidence.zip \
  --record /secure/worldos/economics/retention-record.json \
  --evidence-root /secure/worldos/economics/retention-captures \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 REVIEWER_POLICY_SHA256 \
  --report-out /secure/worldos/economics/retention-verification.json
```

`READY_FOR_INDEPENDENT_REVIEW` means the archive and retrieved bytes match and the supplied record is complete, time-bounded, and internally consistent. It is not a verified remote backup: reports keep `provider_queried`, `assertions_authenticated`, `offhost_retention_verified`, reviewer identity, and reviewer qualification false. `NOT_RUN` indicates missing evidence. A provider must still be independently inspected and the reviewer must assess the captures and record under the organization's retention policy.

### Capture an AWS S3 version directly

For AWS S3, `capture_retention_aws_s3.py` uses the installed AWS CLI and its configured credentials to query the caller identity, exact object version, Object Lock retention/legal hold, bucket versioning and encryption, KMS key state and rotation status when SSE-KMS is used, public-access block, bucket policy status, and object ACL. It downloads that exact version and verifies the bytes against the signed portable economics bundle before producing the raw captures, complete retention record, retrieved bundle, record patch, and capture manifest. SSE-KMS capture requires `kms:DescribeKey`; customer-managed keys also require `kms:GetKeyRotationStatus`. It fails closed unless the exact KMS key is enabled for symmetric encryption and decryption. Rotation status is recorded for review but is not claimed verified or required to be enabled. The output directory must be new; its existing parent must be mode `0700`.

```sh
python3 deploy/economics/capture_retention_aws_s3.py \
  --bundle /secure/worldos/economics/portable-evidence.zip \
  --bucket worldos-economics-retention \
  --key economics/portable-evidence.zip \
  --version-id S3_IMMUTABLE_VERSION_ID \
  --minimum-retention-days 365 \
  --profile worldos-retention-reader \
  --region us-east-1 \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 PACKET_REVIEWER_POLICY_SHA256 \
  --output-dir /secure/worldos/economics/s3-retention-capture

python3 deploy/economics/retention.py verify \
  --bundle /secure/worldos/economics/portable-evidence.zip \
  --restored-bundle /secure/worldos/economics/s3-retention-capture/retrieved-economics-evidence.zip \
  --record /secure/worldos/economics/s3-retention-capture/retention-record.json \
  --evidence-root /secure/worldos/economics/s3-retention-capture \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 PACKET_REVIEWER_POLICY_SHA256 \
  --report-out /secure/worldos/economics/s3-retention-capture/retention-verification.json

python3 deploy/economics/verify_retention_aws_s3_capture.py \
  --bundle /secure/worldos/economics/portable-evidence.zip \
  --capture-dir /secure/worldos/economics/s3-retention-capture \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 PACKET_REVIEWER_POLICY_SHA256 \
  --report-out /secure/worldos/economics/s3-retention-capture-review.json

python3 deploy/economics/verify_retention_aws_s3_capture.py \
  --bundle /secure/worldos/economics/portable-evidence.zip \
  --capture-dir /secure/worldos/economics/s3-retention-capture \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 PACKET_REVIEWER_POLICY_SHA256 \
  --recheck-profile worldos-independent-reviewer \
  --recheck-output-dir /secure/worldos/economics/s3-independent-recheck \
  --region us-east-1 \
  --report-out /secure/worldos/economics/s3-independent-recheck-report.json
```

The capture stops if the requested immutable version does not match, the returned bytes differ, server-side encryption or versioning is absent, Object Lock does not cover the requested window, public access controls are incomplete, or the bucket policy/object ACL is public. It writes a reviewable record patch and exact raw provider responses. The manifest's `provider_queried=true` means these AWS CLI requests returned successfully in the local capture process; it does not mean the offline retention verifier independently queried AWS. The verifier keeps `provider_queried=false`, `assertions_authenticated=false`, and `offhost_retention_verified=false` because its inputs and local AWS CLI configuration are still operator controlled. AWS CLI endpoint overrides, credential custody, account control, response authenticity, independent storage custody, and reviewer qualifications are not verified by this tool. Use a trusted host and inspect its AWS CLI configuration before relying on the capture.

`verify_retention_aws_s3_capture.py` performs no provider calls. It revalidates the signed source bundle and recomputes the capture relationships across the raw provider/access/restore files, exact retrieved object bytes, capture manifest, record patch, and retention record. It rejects contradictory object versions, policy captures that no longer meet the safety checks, edited files, and mismatched record/patch sections. `--report-out` creates an optional deterministic mode-0600 report without overwriting an existing file; its parent directory must already exist with mode 0700. Its `READY_FOR_OFFLINE_RECORD_REVIEW` result is a byte-consistency result for local evidence only; it does not authenticate an AWS response or operator assertion.

Supplying both `--recheck-profile` and `--recheck-output-dir` makes the command repeat the AWS queries and exact-version download using the named profile, preserve that second capture packet, and compare its protection, KMS, access-policy, version, and retrieved-byte data with the original packet. The caller ARN must differ between captures. Configure the profile through a separately controlled AWS identity and trusted CLI environment. A different ARN string and matching responses are still local claims; this does not independently authenticate the human, AWS account, CLI endpoint, or response path. The report says `READY_FOR_INDEPENDENT_PROVIDER_RECHECK` only for this bounded comparison.

The S3 acceptance suite exercises this CLI mode through `retention_review.py prepare` and `verify` with a signed retention `ACCEPT`: its deterministic provider report must bind the captured bundle and operator, the assertion binds the exact report bytes, and the verifier checks that same report using generated OpenSSH reviewer, credential-authority, and checkpoint keys plus signed status histories. A final tamper case changes the report after signing and verifies that the CLI rejects it without writing a result. AWS responses and identities are synthetic; this verifies the software chain but does not establish real reviewer identity, qualification, or provider truth.

The `prepare --outcome ACCEPT` CLI is also exercised against a forged retention report that claims `offhost_retention_verified=true`. Preparation must reject the report because it differs from the deterministic verification result and must leave the assertion path absent. This covers the documented command path; it does not establish actual off-host retention.

The retention reviewer accepts only the exact schema-v1 AWS S3 recheck report fields. Unknown or missing fields fail closed so an added claim cannot silently enter a signed review; changing the provider report requires an explicit schema and verifier update.

Preparing an `ACCEPT` also requires the original bundle, retrieved bundle, capture evidence root, and both pinned packet signer policies. `retention_review.py prepare` reruns the retention verifier against those bytes and refuses to write an assertion unless the supplied report exactly matches the deterministic result. `REJECT` remains available for an incomplete or inconsistent report.

Before a report can be used, its provider, bucket, key, immutable version, and fixed scope statement must match the retention record and the collector's documented limits. A report for a different object or with inflated authentication claims cannot satisfy an `ACCEPT` review even when its bundle digest and caller claims otherwise match.

Complete the initialized `retention-record.json` only from the organization's retention process. Set `object.sha256` and `object.size_bytes` to the uploaded archive values, and record the immutable provider version. Set `protection.observed_utc` to the declared observation time and `retain_until_utc` to the provider-declared expiry; verification checks that the expiry covers `policy.minimum_retention_days` and has not elapsed. Save bounded raw captures at the paths listed in `evidence` and record their SHA-256 values. Include exactly one capture for each required kind: `provider_object_capture`, `access_policy_capture`, and `restore_capture`. Finally, place the object retrieved from that version at `--restored-bundle`, and record its digest and restore start/completion times. A locally consistent record remains an operator assertion and does not establish that the provider actually retained or returned those bytes.

Once verification returns `READY_FOR_INDEPENDENT_REVIEW`, complete the separate-profile recheck and pass its deterministic report to both review commands below. An `ACCEPT` assertion binds the exact retention record, its deterministic verification report, and the provider-recheck report digest. The verifier checks the recheck report's original principal and bundle against the record and requires matching object/KMS, access-policy, version, and restored-byte results. Sign under `worldos-economics-retention-review-v1`, then verify with the same recheck report. The review must use a principal different from the recorded operator and a key different from both keys that signed the economics packet. `ACCEPT` is rejected if the record is `NOT_RUN` or the recheck report is missing or inconsistent. Configure and pin the retention reviewer's allowed-signers file out of band; the signature establishes key possession and exact-byte binding only, not human identity or qualification. Recheck reports remain assertions from the configured AWS CLI environments, not authenticated AWS responses.

```sh
python3 deploy/economics/retention_review.py prepare \
  --record /secure/worldos/economics/retention-record.json \
  --report /secure/worldos/economics/retention-verification.json \
  --bundle /secure/worldos/economics/portable-evidence.zip \
  --restored-bundle /secure/worldos/economics/retrieved/portable-evidence.zip \
  --evidence-root /secure/worldos/economics/retention-captures \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 PACKET_REVIEWER_POLICY_SHA256 \
  --reviewer-principal retention-reviewer \
  --outcome ACCEPT \
  --review-note 'Reviewed the provider captures and exact restored bundle digest.' \
  --reviewed-utc 2026-12-06T21:00:00Z \
  --qualification-ref QUALIFICATION_RECORD_REFERENCE \
  --qualification-policy-sha256 QUALIFICATION_POLICY_SHA256 \
  --conflict-check-ref CONFLICT_CHECK_REFERENCE \
  --provider-recheck-report /secure/worldos/economics/s3-independent-recheck-report.json \
  --assertion-out /secure/worldos/economics/retention-review.json

ssh-keygen -Y sign -f /secure/worldos/economics/retention-reviewer.key \
  -n worldos-economics-retention-review-v1 \
  /secure/worldos/economics/retention-review.json

python3 deploy/economics/retention_review.py verify \
  --bundle /secure/worldos/economics/portable-evidence.zip \
  --restored-bundle /secure/worldos/economics/retrieved/portable-evidence.zip \
  --record /secure/worldos/economics/retention-record.json \
  --evidence-root /secure/worldos/economics/retention-captures \
  --report /secure/worldos/economics/retention-verification.json \
  --assertion /secure/worldos/economics/retention-review.json \
  --signature /secure/worldos/economics/retention-review.json.sig \
  --provider-recheck-report /secure/worldos/economics/s3-independent-recheck-report.json \
  --allowed-signers /secure/worldos/economics/retention-reviewer-allowed-signers \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 PACKET_REVIEWER_POLICY_SHA256 \
  --review-allowed-signers-sha256 RETENTION_REVIEWER_POLICY_SHA256 \
  --reviewer-credential /secure/worldos/economics/reviewer-credential.json \
  --reviewer-credential-signature /secure/worldos/economics/reviewer-credential.json.sig \
  --qualification-authority-allowed-signers /secure/worldos/economics/qualification-authority.allowed_signers \
  --qualification-authority-principal qualification-authority \
  --qualification-authority-allowed-signers-sha256 AUTHORITY_POLICY_SHA256 \
  --reviewer-status-checkpoint /secure/worldos/economics/reviewer-status-checkpoint.json \
  --reviewer-status-checkpoint-sha256 CHECKPOINT_SHA256 \
  --reviewer-status-checkpoint-signature /secure/worldos/economics/reviewer-status-checkpoint.json.sig \
  --reviewer-status-checkpoint-allowed-signers /secure/worldos/economics/checkpoint-approver.allowed_signers \
  --reviewer-status-checkpoint-principal checkpoint-approver \
  --reviewer-status-checkpoint-allowed-signers-sha256 CHECKPOINT_POLICY_SHA256 \
  --reviewer-status-checkpoint-history /secure/worldos/economics/checkpoint-history.json \
  --reviewer-status-checkpoint-history-sha256 CHECKPOINT_HISTORY_SHA256 \
  --reviewer-status-history /secure/worldos/economics/reviewer-status-history.json \
  --reviewer-status-history-sha256 STATUS_HISTORY_SHA256 \
  --reviewer-status /secure/worldos/economics/reviewer-status.json \
  --reviewer-status-signature /secure/worldos/economics/reviewer-status.json.sig \
  --report-out /secure/worldos/economics/signed-retention-review.json
```

`ACCEPT` requires the complete signed reviewer credential and current signed status/checkpoint chain, including the `economics_retention_review` scope. A `REJECT` assertion can be verified without that authorization chain. The signed report records the credential and status digests while leaving `reviewer_identity_verified`, `reviewer_qualification_verified`, and `offhost_retention_verified` false. Configured authority keys prove signature possession and chain consistency, not real-world identity, qualification, provider custody, or Meaning Review.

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

## Portable retention review handoff

`retention_review_bundle.py export` creates a deterministic archive only after replaying the signed retention review. It includes the original and restored economics bundles, retention record and verification report, original capture bytes, independent-profile recheck packet and report, signed review assertion, signature, signer policies, and the reviewer credential/status/checkpoint chain. Export requires the exact signer-policy SHA-256 pins and the authorization inputs accepted by `retention_review.py verify`.

```sh
python3 deploy/economics/retention_review_bundle.py export --help

python3 deploy/economics/retention_review_bundle.py verify \
  --bundle /secure/worldos/economics/portable-retention-review.zip \
  --preparer-allowed-signers-sha256 PREPARER_POLICY_SHA256 \
  --reviewer-allowed-signers-sha256 PACKET_REVIEWER_POLICY_SHA256 \
  --review-allowed-signers-sha256 RETENTION_REVIEW_POLICY_SHA256 \
  --authority-allowed-signers-sha256 QUALIFICATION_AUTHORITY_POLICY_SHA256 \
  --checkpoint-allowed-signers-sha256 STATUS_CHECKPOINT_POLICY_SHA256 \
  --report-out /secure/worldos/economics/portable-retention-review-verification.json
```

Obtain all five signer-policy pins from the reviewer's separately governed configuration and pass them to `verify`; the archive's embedded values must match those out-of-band trust anchors. The verifier checks the deterministic archive inventory and every member digest, then reconstructs the original and independent S3 capture packets, recomputes their offline comparison, and reruns the signed retention and reviewer-authorization verifiers. The result replays validity as of the signed review time so a later audit can reproduce that decision. It does not establish current retention, authenticate AWS responses or source files, prove off-host custody, or verify reviewer identity or qualification. Use mode-0700 evidence directories and mode-0600 input files, including signatures and allowed-signer policies; `ssh-keygen -Y sign` may create a signature with broader permissions, so restrict its mode before export. Treat the archive and reports as sensitive operational evidence and do not commit them to the repository.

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

### Reconcile target-device latency samples

`reconcile_latency.py` computes descriptive p50/p95/p99 end-to-end and queue latency from exact, bounded telemetry-export bytes. Run one measurement per frozen site, task family, policy, and setup scope; do not pool scopes to hide site differences. Use non-PII unique sample IDs and preserve a pre-window `planned_sample_ids` inventory with `sample_plan_frozen_utc` earlier than the measurement start. Every planned request must have exactly one observed row, including failed, held, blocked, and not-run outcomes; an unplanned row is invalid and a missing planned row keeps the result `UNKNOWN`. The input contract is illustrated by [latency-samples.template.json](latency-samples.template.json). `telemetry_complete` is an operator assertion; the report does not prove that the export is complete or representative.

#### Sign the freeze before the measurement window

Use [latency-freeze.template.json](latency-freeze.template.json) to capture the exact measurement scope, start/end, target limits, and planned sample IDs. Prepare the canonical bytes before the window begins:

```sh
python3 deploy/economics/latency_freeze.py prepare \
  /secure/worldos/economics/latency-freeze-input.json \
  --freeze-out /secure/worldos/economics/latency-freeze.json

ssh-keygen -Y sign -f /secure/worldos/economics/latency-freeze-preparer.key \
  -n worldos-latency-freeze-v1 \
  /secure/worldos/economics/latency-freeze.json

python3 deploy/economics/latency_freeze.py verify \
  /secure/worldos/economics/latency-freeze.json \
  --signature /secure/worldos/economics/latency-freeze.json.sig \
  --allowed-signers /secure/worldos/economics/latency-freeze.allowed_signers \
  --allowed-signers-sha256 FREEZE_POLICY_SHA256 \
  --principal latency-preparer \
  --report-out /secure/worldos/economics/latency-freeze-verification.json
```

Retain the freeze bytes, detached signature, signer policy and their digests in the governed measurement store before collecting samples. The packet's normalized `latency_records` row must reference all three source artifacts (`freeze_ref`, `freeze_signature_ref`, `freeze_policy_ref` and corresponding hashes) and `freeze_principal`. Packet build and replay verify the signature under the caller-pinned policy, require a freeze principal different from the cost packet preparer, and compare scope, targets, plan IDs, and freeze time against the telemetry and cost measurement.

The signature proves possession of a configured key over exact bytes; OpenSSH does not provide a trusted signing timestamp. The signed `frozen_utc` remains a claim. To prove the record existed before collection, retain it in a separately governed append-only or trusted timestamp service before the window. The verifier deliberately reports `freeze_time_authenticated: false`, signer identity false, and sample representativeness false.

For a trusted timestamp service that issues RFC 3161 responses, first create a request over the exact freeze bytes and send that request to the service:

```bash
python3 deploy/economics/latency_timestamp.py request \
  /secure/worldos/economics/latency-freeze.json \
  --request-out /secure/worldos/economics/latency-freeze.tsq
```

Keep the exact request and response bytes. Verify both against the exact freeze and separately governed TSA trust certificate:

```bash
python3 deploy/economics/latency_timestamp.py verify \
  /secure/worldos/economics/latency-freeze.json \
  /secure/worldos/economics/latency-freeze.tsr \
  /secure/worldos/trust/latency-tsa.pem \
  --request /secure/worldos/economics/latency-freeze.tsq \
  --request-sha256 '<out-of-band request SHA-256>' \
  --tsa-certificate-sha256 '<out-of-band certificate SHA-256>' \
  --report-out /secure/worldos/economics/latency-timestamp-verification.json
```

The verifier checks that the token matches the caller-pinned request, including its nonce and any requested policy, and separately checks the token's message imprint against exact freeze bytes. Its report says `request_nonce_verified` when the request was checked. It decodes the token generation time, then asks OpenSSL to validate the signature, exact-freeze imprint, and pinned certificate chain at that signed generation time. It then compares token time with `start_utc`. This supports historical replay after a timestamp certificate expires, while still requiring the certificate to have been valid at issuance. To check signer revocation, also pass a caller-pinned CRL and the exact TSA signer certificate embedded in the token, together with out-of-band SHA-256 pins for both:

```bash
python3 deploy/economics/latency_timestamp.py \
  /secure/worldos/economics/latency-freeze.json \
  /secure/worldos/economics/latency-freeze.tsr \
  /secure/worldos/trust/latency-tsa-root.pem \
  --tsa-certificate-sha256 '<out-of-band trust-certificate SHA-256>' \
  --crl /secure/worldos/trust/latency-tsa.crl \
  --crl-sha256 '<out-of-band CRL SHA-256>' \
  --tsa-signer-certificate /secure/worldos/trust/latency-tsa-signer.pem \
  --tsa-signer-certificate-sha256 '<out-of-band signer-certificate SHA-256>' \
  --report-out /secure/worldos/economics/latency-timestamp-verification.json
```

OpenSSL confirms that the supplied signer certificate is present in the token and checks its chain and CRL status at token time. Without both extra files and pins, revocation remains `NOT_CHECKED`. To bind timestamp evidence into signed economics packet replay, add `timestamp_token_ref`, `timestamp_token_sha256`, `tsa_certificate_ref`, and `tsa_certificate_sha256` to the normalized latency row and include those files in the source manifest. When the exact request is retained, also add `timestamp_request_ref` and `timestamp_request_sha256`. If checking revocation, add `tsa_crl_ref`, `tsa_crl_sha256`, `tsa_signer_certificate_ref`, and `tsa_signer_certificate_sha256`, and include those files. Each group must be complete; partial evidence is rejected. Packet replay recomputes the timestamp report, including request nonce verification and `TIMESTAMP_NOT_PREWINDOW` when a valid token was issued at or after measurement start. The portable evidence bundle carries and replays these bytes. Certificate and CRL pins are only as trustworthy as their external governance. This verifier does not establish real-world TSA identity, clock quality, or sample representativeness.

```sh
python3 deploy/economics/reconcile_latency.py \
  /secure/worldos/economics/target-device-latency.json \
  --output /secure/worldos/economics/target-device-latency-report.json
```

The CLI rejects duplicate JSON keys and sample IDs, unknown fields, invalid or out-of-window timestamps, negative/non-finite values, queue time greater than end-to-end time, symlinked/non-regular inputs, and files over 5 MiB. It records the exact input SHA-256, uses nearest-rank percentiles, and creates a private report without overwrite. `READY_FOR_REVIEW` means only that the supplied input asserts completeness, all planned IDs appear exactly once, and structural checks pass. The report keeps source authenticity, representativeness, and independent-review flags false; it does not verify a setup identity, safety event, or physical result. To bind the telemetry into the signed economics packet, add a normalized `latency_records` row with `source_ref`, `source_sha256`, `site`, `task_family`, `verified_setup_id`, `targets_frozen_utc`, `targets`, the three signed-freeze source references and hashes, and `freeze_principal`. Packet replay requires the signed freeze to match the cost measurement, telemetry scope, targets, sample IDs, and freeze timestamp. The signed report compares recomputed percentiles with the operator-declared limits and records `MEETS_PREDECLARED_TARGETS` or `MISSES_PREDECLARED_TARGETS`. The latency decision remains separate from cost readiness and does not authenticate any claim. If a packet declares latency sources but their completeness assertion is false, the verifier rejects reviewer outcome `ACCEPT`; `ACKNOWLEDGE_UNKNOWN` remains available. `ACCEPT` is also rejected when any declared scope misses its predeclared latency targets. An `ACCEPT` over a packet with latency sources therefore covers structurally complete data meeting operator-declared limits, not the limits’ appropriateness, source truth, or representativeness. No latency values from the synthetic tests or template are observations about WorldOS.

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
