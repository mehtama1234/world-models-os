# Production release, incident, and rollback procedure

This is an operator acceptance procedure, not evidence that WorldOS is deployed or that a production rollback has been exercised. Deterministic fleet and recovery tests run in CI; they do not establish target-site safety, private observability, identity, on-call readiness, or rollback performance on a deployment topology.

For a local PostgreSQL-backed API and private Prometheus reference topology, use the [production Compose stack](../production/README.md). Its end-to-end acceptance proves container wiring only; it does not satisfy any production release check by itself.

## Manual signed image publication

The `WorldOS CI Gate` workflow exposes a `workflow_dispatch` input named `publish_release_image`, defaulting to `false`. Dispatch it on `main` with that input enabled only when an operator intends to publish the reviewed source. The publication job waits for platform acceptance, PostgreSQL backup/restore integration, and zero-GPU labs/governance/source-pin gates. It pushes an immutable run-specific GHCR tag, creates SLSA provenance and a CycloneDX image SBOM, signs both with GitHub Actions OIDC through cosign, verifies the resulting attestations against the exact source/run/image, and retains the SBOM, predicate, verification envelopes, and image reference as a 90-day workflow artifact.

This repository change provides the gated path; it does not publish an image by itself. Until an operator dispatches it and verifies the completed hosted run, signed registry provenance and deployment image identity remain `NOT_RUN`. The workflow artifact is a transport receipt, not governed off-host retention or production deployment evidence.

## Machine-checkable acceptance record

Start with [`record.template.json`](record.template.json), fill it from the governed deployment evidence system, and validate it before recording a decision:

```bash
cp deploy/releases/record.template.json /tmp/worldos-release-record.json
python3 deploy/releases/validate_record.py /tmp/worldos-release-record.json
```

The version 6 template intentionally validates as `NOT_RUN`. A `PASS` decision requires the full source commit, immutable image digest, a pinned runtime report binding the running container to that digest and commit, ordered UTC window, declared sites/task strata/hardware and candidate/incumbent revisions, all three required hosted CI jobs green for the same commit, every release check set to `PASS`, and at least one governed evidence reference with a 64-character lowercase SHA-256 digest for each check. It also requires a signed build-provenance record and SBOM digest whose source commit, repository, and image subject match the release record. Unknown or missing checks, duplicate JSON keys, and malformed or incomplete fields fail validation. These digests are supplied by the operator; the validator does not fetch evidence or recalculate hashes. Use references into the governed evidence system; never include credentials or raw customer data in this file. Keep `HOLD` or `NOT_RUN` when a criterion is unresolved.

## Production configuration receipt

Start the Compose reference stack through [`deploy/production/start.sh`](../production/start.sh), which runs the local configuration and Docker-network preflight before bringing up services. Preserve its mode-0600 `production-config-preflight.json` report, pin and verify its exact bytes, then add that evidence to `checks.production_identity_and_worker_security`:

```sh
python3 deploy/releases/pin_evidence.py \
  /secure/worldos/deployment/production-config-preflight.json \
  --ref evidence://release/RELEASE_ID/production-config-preflight \
  > /tmp/worldos-production-config-pin.json
python3 deploy/releases/verify_evidence.py \
  /secure/worldos/deployment/production-config-preflight.json \
  /tmp/worldos-production-config-pin.json
```

Copy the resulting `ref` and `sha256` into the release record. This receipt confirms the local secret-file checks, HTTPS endpoint syntax, digest-pinned references, and Docker network existence at preflight time. It is not signed, does not authenticate the Docker host or identity provider, and explicitly leaves destination allowlists `UNKNOWN`; supply independent deployment-owned evidence for those requirements and leave the release check `HOLD` or `NOT_RUN` until they are verified.

To prepare `checks.exact_commit_ci` evidence, generate the verifier report and pin its exact bytes:

```sh
python deploy/releases/verify_ci.py \
  --repository OWNER/REPO \
  --run-id RUN_ID \
  --source-commit FULL_40_CHARACTER_SHA \
  > /tmp/worldos-ci-verification.json
```

The verifier accepts only the `WorldOS CI Gate` workflow from `.github/workflows/worldos-ci.yml`, requires a completed successful `push` or `workflow_dispatch` run on `main` from the requested repository (never a fork), checks the exact commit, and checks the platform acceptance, PostgreSQL backup/restore, and zero-GPU labs/governance/source-pin jobs individually. A public repository can be checked without credentials; set `GITHUB_TOKEN` when authenticated API access is needed. API failures, rate limits, missing jobs, and mismatches fail closed. Store the JSON output in the governed evidence system and set `ci.repository`, `ci.run_id`, `ci.source_commit`, and all three `ci.jobs` values from the verified report. Add its governed reference and SHA-256 to `checks.exact_commit_ci.evidence`.

### Bind synthetic Alertmanager evidence without asserting production readiness

The CI artifact `worldos-alert-lifecycle-COMMIT-run-RUN_ID` contains a mode-0600 report for the synthetic firing, retry, deduplication, recovery, and restart acceptance. Download that exact artifact, then prepare a separate release record with the report digest and an independently checked hosted run:

```sh
gh run download RUN_ID --repo OWNER/REPO \
  --name worldos-alert-lifecycle-COMMIT-run-RUN_ID \
  --dir /secure/evidence/alert-lifecycle
chmod 600 /secure/evidence/alert-lifecycle/worldos-alert-lifecycle-COMMIT.json
python3 deploy/releases/bind_alert_lifecycle_evidence.py \
  --record deploy/releases/record.template.json \
  --alert-report /secure/evidence/alert-lifecycle/worldos-alert-lifecycle-COMMIT.json \
  --output /secure/evidence/release-record-with-alert-packet.json \
  --source-commit FULL_40_CHARACTER_SHA \
  --repository OWNER/REPO \
  --workflow-run-id RUN_ID \
  --evidence-ref evidence://release/RELEASE_ID/alert-lifecycle \
  --ci-evidence-ref evidence://release/RELEASE_ID/exact-ci
```

The binder verifies the report's source digests, event counts, commit, repository, and run ID; it also queries GitHub to confirm the same successful main run and required jobs. It adds the report and deterministic CI-verification digest to the selected governed references and copies the verified CI metadata into the release record. Both `checks.private_telemetry_and_alerting.status` and `checks.exact_commit_ci.status` remain `NOT_RUN`, as does the overall decision. Synthetic same-host notification evidence does not establish production destination delivery or human response.

The release-record CLI then repeats the live GitHub check for every `PASS` record, writes a fresh deterministic report, and requires that report's SHA-256 to match the recorded evidence pin:

```sh
python deploy/releases/validate_record.py /path/to/release-record.json \
  --ci-report-out /tmp/worldos-ci-verification.json \
  --runtime-report /secure/evidence/running-image.json \
  --sbom /secure/evidence/image-sbom.cdx.json \
  --provenance-report-out /tmp/worldos-provenance-verification.json \
  --provenance-response-out /secure/evidence/verified-provenance-envelope.json \
  --sbom-response-out /secure/evidence/verified-sbom-envelope.json \
  --recovery-record /secure/evidence/postgres-recovery-record.json \
  --recovery-evidence-root /secure/evidence/postgres-recovery-artifacts \
  --recovery-report-out /tmp/worldos-recovery-verification.json \
  --recovery-signature /secure/evidence/postgres-recovery-record.json.sig \
  --recovery-allowed-signers /secure/recovery-keys/allowed_signers \
  --recovery-principal recovery-operator \
  --production-config-report /secure/evidence/production-config.json \
  --production-config-report-out /tmp/worldos-production-config-verification.json \
  --worker-acceptance-record /secure/evidence/worker-mesh-acceptance.json \
  --worker-acceptance-evidence-root /secure/evidence/worker-mesh-artifacts \
  --worker-acceptance-report-out /tmp/worldos-worker-acceptance-verification.json \
  --worker-review-assertion /secure/evidence/worker-mesh-review-assertion.json \
  --worker-review-signature /secure/evidence/worker-mesh-review-assertion.json.sig \
  --worker-allowed-signers /secure/worker-review/allowed_signers \
  --worker-allowed-signers-sha256 GOVERNED_ALLOWLIST_SHA256
```

All listed arguments are mandatory for a `PASS`; a structural-only pass is not possible through the CLI. The release CLI recomputes the worker packet against its staged evidence root, requires its test window to fit inside the release window and its worker hardware to match the declared release scope, and verifies a signed reviewer `ACCEPT` assertion over the exact packet bytes against the supplied, digest-pinned `allowed_signers` policy. It consumes the verifier report from captured process output, validates it in memory, and writes the deterministic report itself with exclusive creation and mode `0600`; this avoids reopening a child-written report path during release binding. The report must be SHA-256-pinned in `checks.worker_mesh_acceptance.evidence`. Its decision remains `READY_FOR_INDEPENDENT_REVIEW`; the report explicitly keeps operator facts unauthenticated, reviewer identity/qualification unverified, and technical acceptance unissued. A signature establishes configured-key possession and byte binding only. The separate `independent_review` release check and governed Meaning Review still require an authorized, qualified human.

The release CLI also validates the exact redacted production preflight report, checks its schema and all affirmative local configuration checks, preserves destination allowlists as `UNKNOWN`, validates retention fields across production-preflight schemas 2–6, recomputes schema-v4/v5/v6 worker TLS monitor and alert-rule source hashes against the current checkout, and binds schema-v5/v6 Alertmanager reference configuration and acceptance sources. For schema v6 it also validates the redacted configured-host match status, allowlist count, and normalized-list digest before including them in the deterministic summary. The runtime monitor state remains `UNKNOWN`; source identity does not prove current metrics or alert delivery, emits a deterministic summary pinned in `checks.production_identity_and_worker_security.evidence`, and requires the exact preflight-report digest under both `production_identity_and_worker_security.evidence` and `private_telemetry_and_alerting.evidence`. The summary records the configured local Prometheus retention and preserves off-host telemetry retention as `UNKNOWN`; the report describes configuration, not running TSDB or archive behavior. This proves the local preflight report is internally consistent; it does not authenticate the Docker host, identity provider, image signatures, or deployment. The release CLI also runs `deploy/database/verify_recovery_record.py` against the staged recovery record and evidence root, requires a validated `PASS`, verifies the exact record bytes against the configured OpenSSH signature allowlist and principal, writes a deterministic report, and requires its SHA-256 in `checks.database_recovery.evidence`. The verified signature principal must equal the recovery record’s claimed independent reviewer principal. This proves that the allowlisted key signed that assertion, but not reviewer identity, qualification, independence, or deployment facts. The packet verifier checks structure and staged bytes. The command recomputes the exact runtime-report digest and cross-checks its container ID, image config ID, image reference/digest, source commit, and stated verification scope against the release record. This checks report consistency, not Docker host authenticity or continued runtime state. A public repository can be queried without credentials; set `GITHUB_TOKEN` when authenticated API access is needed. API failures, rate limits, missing jobs, mismatches, or report-digest differences fail closed. It also verifies the signed SLSA and CycloneDX attestations against the exact immutable image, source workflow/run/commit, and supplied SBOM bytes. The verifier also requires `build_provenance.attestation_sha256` to match the exact cosign verified provenance response envelope. It preserves both exact verified cosign response envelopes at new output paths and refuses to overwrite any of the three provenance output files. The verified SBOM envelope and deterministic report must each have their own SHA-256-pinned entry under `checks.signed_build_provenance.evidence`; the provenance envelope digest is pinned by `build_provenance.attestation_ref` and `build_provenance.attestation_sha256`. This does not verify physical evidence or other release checks. The Python `validate_record` function remains available for offline structural checks of `NOT_RUN` templates and tests.

For release `PASS`, include a signed off-host telemetry packet based on [`telemetry-retention-record.template.json`](telemetry-retention-record.template.json), schema version 2. It must bind the remote archive digest and version to the deployment and exact Prometheus retention from the production preflight, declare a coverage window at least as long as that configured retention, and include encrypted/versioned object declarations, a retention lock, a minimum retention period of at least 15 days, an opaque access-policy reference, and SHA-256-pinned raw provider evidence. Record the source Prometheus version. The packet also requires a restore drill: retrieve the exact recorded remote object version through the approved recovery path, compare the retrieved archive digest, restore it into a separate empty Prometheus deployment using the same Prometheus version, record the measured UTC window, and run predeclared queries that confirm the archived time range and expected metrics are queryable. Store only privacy-reviewed restore outputs and logs under the evidence root. Bind the exact archive digest, distinct restore deployment, version, duration, query-check reference, and staged restore evidence into the packet. Keep the receipt and its restore decision `NOT_RUN` until those artifacts exist. Sign its exact bytes under the `worldos-telemetry-retention-v1` namespace using the independently governed telemetry-review key:

```bash
ssh-keygen -Y sign -f /secure/telemetry-review/review-key \
  -n worldos-telemetry-retention-v1 \
  /secure/worldos/release/telemetry-retention-record.json
```

For release `PASS`, record the independent reviewer principal, qualification reference and SHA-256 policy pin, conflict-check reference, and review time in the packet. Obtain a credential from the externally governed qualification authority using [`telemetry-reviewer-authorization-credential.template.json`](telemetry-reviewer-authorization-credential.template.json). Its scope is exactly `private_telemetry_retention` and its validity window must contain the packet's `reviewed_utc`. The credential must bind the telemetry reviewer principal, exact telemetry reviewer allowed-signers digest, and the same qualification reference and policy digest. Sign its exact bytes with the qualification authority key under the separate `worldos-reviewer-authorization-v1` namespace. Also supply a fresh, authority-signed credential status snapshot from [`reviewer-authorization-status.template.json`](reviewer-authorization-status.template.json), with a sequence and validity window that covers `reviewed_utc`, signed under `worldos-reviewer-authorization-status-v1`. Pin the current minimum sequence, authority allowlist digest, exact status-history manifest digest, and exact tip snapshot digest and sequence in a separately governed, digest-pinned checkpoint based on [`reviewer-authorization-status-checkpoint.template.json`](reviewer-authorization-status-checkpoint.template.json). The checkpoint validity window must cover `reviewed_utc` and be no longer than 24 hours. Obtain a detached OpenSSH signature over the exact checkpoint bytes from a configured checkpoint approver whose principal differs from the qualification-authority principal. Use a separately governed allowed-signers file and digest for that approver. Advance the checkpoint floor and status-history anchor when the authority publishes a newer accepted sequence. For key rotation, stage the new authority allowlist and a newly governed and signed checkpoint that binds its digest before accepting status snapshots signed under the new keys. The verifier rejects status below the checkpoint floor, checkpoints with invalid signatures, and checkpoints that do not bind the supplied authority allowlist or status-history tip. The checkpoint and signer inputs prove only byte binding and configured-key possession; they do not establish identity, role, separation of control, history completeness, or the authority's actual latest sequence.

```bash
ssh-keygen -Y sign \
  -f /secure/worldos/qualification/authority-key \
  -n worldos-reviewer-authorization-v1 \
  /secure/worldos/release/telemetry-reviewer-authorization.json
ssh-keygen -Y sign \
  -f /secure/worldos/qualification/authority-key \
  -n worldos-reviewer-authorization-status-v1 \
  /secure/worldos/release/telemetry-reviewer-status.json
sha256sum /secure/worldos/release/telemetry-reviewer-status-checkpoint.json
ssh-keygen -Y sign \
  -f /secure/worldos/checkpoint-approval/checkpoint-approver-key \
  -n worldos-reviewer-authorization-status-checkpoint-v1 \
  /secure/worldos/release/telemetry-reviewer-status-checkpoint.json
```

Add the packet, evidence root, generated report path, telemetry signature and allowlist, reviewer credential and status snapshot with signatures, status checkpoint and its governed digest, checkpoint approval signature and its distinct signer policy, and the qualification-authority allowlist and principal to the release CLI. The complete option set includes `--telemetry-retention-record`, `--telemetry-retention-evidence-root`, `--telemetry-retention-report-out`, `--telemetry-retention-signature`, `--telemetry-retention-allowed-signers`, `--telemetry-retention-principal`, `--telemetry-retention-allowed-signers-sha256`, `--telemetry-reviewer-credential`, `--telemetry-reviewer-credential-signature`, `--telemetry-reviewer-status`, `--telemetry-reviewer-status-signature`, `--telemetry-reviewer-status-checkpoint`, `--telemetry-reviewer-status-checkpoint-sha256`, `--telemetry-reviewer-status-checkpoint-signature`, `--telemetry-reviewer-status-checkpoint-allowed-signers`, `--telemetry-reviewer-status-checkpoint-principal`, `--telemetry-reviewer-status-checkpoint-allowed-signers-sha256`, `--telemetry-reviewer-status-checkpoint-history`, `--telemetry-reviewer-status-checkpoint-history-sha256`, `--telemetry-reviewer-status-history`, `--telemetry-reviewer-status-history-sha256`, `--telemetry-qualification-authority-allowed-signers`, `--telemetry-qualification-authority-principal`, and `--telemetry-qualification-authority-allowed-signers-sha256`. Pin the packet, exact checkpoint and status history manifests, and resulting report digests under `checks.private_telemetry_and_alerting.evidence`. Signature verification proves configured-key possession and exact-byte binding only; the report keeps `assertions_authenticated`, `reviewer_identity_verified`, and `reviewer_qualification_verified` false. It does not authenticate the storage provider, remote object, policy enforcement, restore outcome, reviewer identity, qualification, checkpoint source, signer roles, or actual status freshness. Those remain subject to independent review.

For `build_provenance`, record the source repository, the trusted build workflow identity and run ID, the exact source commit, the immutable image reference and digest, the SBOM digest, and a governed reference plus SHA-256 for the signed attestation. The release-record CLI invokes the repository-owned attestation verifier before a `PASS`: it verifies the signature and issuer, exact image subject, source/workflow/run binding, and supplied CycloneDX SBOM, and checks that `build_provenance.attestation_sha256` matches the exact verified provenance envelope. It preserves both exact verified cosign response envelopes and writes a deterministic verification report whose digest must be pinned in `checks.signed_build_provenance.evidence`; all three output paths must be new files. Pin both envelope files and the report in the signed-provenance evidence list; the provenance envelope is also pinned in `build_provenance`. An independent reviewer must still assess the governed release evidence and review decision. Also confirm the running deployment reports the same image digest and fill `runtime_image` from the pinned runtime report. The verifier establishes signatures and bindings at validation time, not deployment identity or human review. Without the signed artifacts, SBOM, and deployment digest evidence, leave these checks `NOT_RUN`.

`verify_build_provenance.py` supplies a repository-owned verifier for registries that expose Sigstore attestations created by GitHub Actions. Install a trusted `cosign` release, preserve the final CycloneDX SBOM, and run:

```bash
python3 deploy/releases/verify_build_provenance.py \
  --repository OWNER/REPO \
  --workflow .github/workflows/build.yml \
  --run-id 123456789 \
  --source-commit FULL_GIT_SHA \
  --image-ref ghcr.io/OWNER/IMAGE@sha256:IMAGE_DIGEST \
  --sbom /secure/evidence/image-sbom.cdx.json \
  --provenance-response-out /secure/evidence/verified-provenance.json \
  --sbom-response-out /secure/evidence/verified-sbom-attestation.json \
  > /secure/evidence/verified-build-provenance.json
```

The verifier asks cosign to verify both SLSA provenance and CycloneDX attestations with the GitHub Actions OIDC issuer and exact `refs/heads/main` workflow identity. It checks both subjects against the immutable image digest, then checks the SLSA source repository, workflow path, commit, and run ID. The signed SBOM predicate must match the supplied CycloneDX object; its raw-file SHA-256 is included in the machine-readable report. A cosign failure, absent attestation, unsupported predicate, wrong identity, mutable tag, duplicate JSON keys, or any binding mismatch fails closed. The two response files preserve cosign's exact verified envelopes, and output paths must be new files. Preserve the verifier report, response files, and exact image/SBOM bytes in the governed evidence store. This verifier can validate attestations from the gated manual CI publication job or another trusted build. The verifier does not establish that a deployment runs that image, authenticate human operators, or replace independent release review.

For the Docker Compose reference deployment, verify the running container against the same immutable image and source revision after rollout:

```bash
python3 deploy/releases/verify_running_image.py \
  --container worldos-api-1 \
  --image-ref ghcr.io/OWNER/IMAGE@sha256:IMAGE_DIGEST \
  --source-commit FULL_GIT_SHA \
  --output /secure/evidence/running-image.json
python3 deploy/releases/pin_evidence.py /secure/evidence/running-image.json \
  --ref evidence://release/record-id/running-image
```

The verifier checks that Docker reports exactly one running, healthy container configured with the reviewed immutable reference, that its image `RepoDigests` contains that reference, and that the image revision label matches the reviewed source commit. The JSON report includes the container and image config IDs and observation time. Preserve and pin its exact bytes, then copy its `container_id`, `image_config_id`, `image_ref`, `source_commit`, and report reference/digest into `runtime_image` and `checks.running_image_identity` in schema-v6 release records. The record validator checks those values agree with the build provenance and pinned report. This is a point-in-time local Docker inspection, not a signed cluster identity or proof of continued runtime state; for Kubernetes or another runtime, retain independently governed native evidence and do not mark this Docker check PASS until an approved verifier exists.

CI retains two complementary inventories. The deterministic CycloneDX 1.6 Python input inventory comes from `platform/backend/requirements-prod.lock` and is verified against that lock. Reproduce it with `python3 deploy/releases/python_lock_sbom.py --write /tmp/worldos-python-lock-sbom.json`; verify it with `--verify /tmp/worldos-python-lock-sbom.json`. Separately, the PostgreSQL integration job scans the built, non-root API image with Syft `v1.57.2` and retains its CycloneDX SBOM with a binding record and a Python dependency reconciliation report. `reconcile_image_dependencies.py` compares every discovered Python distribution in the image against the lock for Linux CPython, accounting for its platform markers; the final image removes pip after locked dependency installation so the base image's package manager is not an unexplained extra. The report and SBOM are retained together. This check covers Python distributions only, not operating-system package policy. `bind_image_sbom.py` checks the SBOM format and nonempty component list, reads the Docker image ID and source revision label from the local image, and binds those to the SBOM SHA-256, source commit, repository, and workflow run. These are unsigned CI receipts: they do not publish the image, authenticate the scanner or workflow, or prove that a deployment runs those bytes. Production release PASS still requires an independently verified final-image SBOM, trusted signed attestation, and evidence of the actual deployed digest.

Generate each evidence pin from a local file using the helper below. It reads the file in bounded chunks and prints only the governed reference and digest; it does not copy or upload the file:

```bash
python3 deploy/releases/pin_evidence.py /secure/export.json --ref evidence://release/record-id
```

Copy the JSON object into the relevant check's `evidence` array. Re-run the command against the same governed artifact before submission if the file changes. The helper does not determine whether the file is a trustworthy or representative source.

Keep the generated pin as a small JSON file and verify it against the preserved evidence bytes before finalizing the release record:

```bash
python3 deploy/releases/pin_evidence.py /secure/export.json --ref evidence://release/record-id > /tmp/evidence-pin.json
python3 deploy/releases/verify_evidence.py /secure/export.json /tmp/evidence-pin.json
```

Verification detects a mismatch between the local file and saved digest. It still does not authenticate the reference, consent, sampling frame, or evidence source.

The validator checks structure and internal consistency only. It does not open or authenticate arbitrary referenced evidence, confirm that an external CI run belongs to the stated commit, assess reviewer qualifications, or prove production readiness. The worker packet and database recovery arguments are explicitly revalidated by their repository verifiers, but their signatures do not qualify reviewers or authenticate operator facts. The evidence owner and independent reviewer remain responsible for those checks.

## Entry conditions

Before scheduling a production or physical-site release, record:

- A release ID, source commit, deployment image digest, API and frontend versions, candidate and incumbent policy revisions, and the exact sites and task strata in scope.
- A named release owner, site operator, incident lead, rollback authority, and independent reviewer, with an approved maintenance and communication window.
- The required hosted CI run for the exact source commit, all required job results, the technical passport and evidence-chain references, and any separate human Meaning Review decision needed for published vision or research claims.
- The site safety plan, external emergency stop authority, deployment identity and worker credentials, private telemetry destination, alert contacts, and the approved production database recovery procedure.
- Frozen service objectives and decision limits for the target hardware and workload: latency window and percentile, error and safety-intervention limits, worker heartbeat and queue limits, telemetry freshness, and required availability. Use deployment-approved values; the local fleet defaults are not target-site SLO evidence.
- The rollout stages, observation windows, minimum evidence at each stage, and explicit go, hold, and rollback decisions. Preserve `UNKNOWN` for any unavailable measure.

If any required owner, site authority, identity control, alert route, telemetry source, recoverable database state, or predeclared decision limit is missing, mark release readiness `NOT_RUN`. Do not enable physical actuation on the strength of synthetic or single-host acceptance.

## Before rollout

1. Confirm the source commit and image digest match the reviewed release record. Verify the hosted CI result against that exact commit; a green run on another revision does not qualify it. After rollout, verify and preserve the running image identity report for the actual API container.
   The workflow can publish and sign an immutable candidate image when an operator manually dispatches `WorldOS CI Gate` on `main` with `publish_release_image=true`; the default remains false and required acceptance jobs must pass first. Unless that dispatch has completed and its exact attestations and deployed digest have been independently checked, the operator must keep provenance and runtime identity `NOT_RUN`. A source label or successful CI image build is not proof of deployed image identity.
2. Verify the kernel evidence chain and passport for the candidate revision. A locked shadow deployment may be used to collect non-actuating telemetry when the passport is not issued; it must remain locked and cannot be promoted to actuation.
3. Verify the current fleet event chain and confirm the incumbent revision is available at each site. Confirm the physical site's independent stop mechanism and rollback owner are reachable.
4. Call `GET /api/v1/ready` through the deployed API path. Require HTTP 200 and record its non-secret status; HTTP 503 is a hold. Production readiness also requires a reachable PostgreSQL backend; SQLite is development-only. This does not replace the separate worker, device, telemetry, alert, safety, or evidence checks below.
5. Verify production API and worker authentication, TLS and network policy, metrics authorization, alert delivery, and backup/restore evidence. Record the underlying governed evidence references, not credentials or customer data.
6. Capture the pre-release baseline and confirm that live measurements can be distinguished from worker-reported values, simulations, and replay artifacts.

## Staged release and monitoring

Use the deployment's approved rollout controller and the WorldOS fleet stages. Advance only after the frozen observation window and all stage-specific checks pass. Preserve the site's task stratum, candidate revision, event receipts, and raw telemetry reference at each decision.

During every stage, monitor the frozen latency and queue objectives, worker availability and heartbeat freshness, route failures and fallbacks, safety interventions, task failures, evidence-chain integrity, and alert delivery. Missing or stale telemetry is not a passing observation. Record every hold or intervention and who made the decision.

The current fleet engine automatically rolls a site back to the incumbent and halts fleet promotion when its implemented telemetry triggers fire. Those deterministic trigger thresholds do not replace the deployment's target-specific SLOs or a site's independent safety controls.

## Incident and rollback

Rollback immediately when a frozen safety limit or service objective is breached, an evidence chain is invalid, required telemetry or alerting is unavailable, the candidate identity differs from the release record, or the site operator calls for a stop. Use the site's independent safety mechanism if needed; do not rely on the WorldOS API as the sole emergency stop.

1. Stop further promotion and prevent new candidate work from entering the affected site. The site operator contains physical risk using the approved site procedure.
2. If the fleet controller has not already rolled the site back, follow the deployment's tested rollback mechanism to restore the named incumbent. Do not edit fleet state or fabricate telemetry to force a transition.
3. Verify the site's active revision, fleet halt status, rollback trigger record, and immutable fleet event chain through the deployed control plane. Record verification output and timestamps in the governed incident record.
4. Preserve the exact release artifacts, route and site telemetry receipts, alert evidence, relevant logs, operator actions, and database recovery point references under the deployment's access and retention controls. Do not delete or overwrite evidence while investigating.
5. Notify the named incident lead and affected site owners through the approved channel. Record containment, customer or operator impact assessment, unresolved safety concerns, and the owner for each follow-up.
6. Keep the candidate halted until the incident is reviewed. Recovery requires the existing site-scoped recovery flow: fresh persisted physical observations after rollback, a sealed certificate for the candidate revision, disjoint train/validation lineage, a new verified kernel chain, and an issued passport. Reuse of pre-rollback observations or a caller-supplied status flag cannot satisfy this gate.

## Acceptance record

Store the completed JSON record in the deployment's governed evidence system and link provider evidence there. A `PASS` requires every criterion and its source evidence. `NOT_RUN`, missing evidence, and inconclusive results do not pass. The validator's required check IDs correspond to the criteria below.

| Field | Initial state |
| --- | --- |
| Release ID, source commit, image digest, and UTC window | `NOT_RUN` |
| Scope: sites, task strata, hardware, candidate and incumbent revisions | `NOT_RUN` |
| CI run and required job conclusions for the exact commit | `NOT_RUN` |
| Passport, evidence-chain verification, and governed claim review references | `NOT_RUN` |
| Signed build provenance, source/workflow binding, SBOM digest, and running image digest match | `NOT_RUN` |
| Named release, site, incident, rollback, and review owners | `NOT_RUN` |
| Frozen SLOs, safety limits, stage windows, and decision thresholds | `NOT_RUN` |
| Production identity, worker security, private telemetry, and alert evidence | `NOT_RUN` |
| Cross-host worker acceptance packet with signed review assertion | `NOT_RUN` |
| Baseline and per-stage measurements with evidence references | `NOT_RUN` |
| Rollback trigger, incumbent restoration, event-chain verification, and measured time | `NOT_RUN` |
| Incident impact, interventions, deviations, and follow-up owners | `NOT_RUN` |
| Recovery decision and any new post-rollback evidence references | `NOT_RUN` |
| Independent reviewer, decision, and review timestamp | `NOT_RUN` |

The template's required CI job IDs are `platform-acceptance`, `postgres-backup-integration`, and `zero-gpu-labs`. Schema version 6 also requires the `worker_mesh_acceptance` check alongside `exact_commit_ci`, `signed_build_provenance`, `running_image_identity`, `passport_and_evidence_chain`, `named_owners_and_authority`, `frozen_slos_and_safety_limits`, `production_identity_and_worker_security`, `private_telemetry_and_alerting`, `database_recovery`, `baseline_and_stage_measurements`, `rollback_and_event_chain`, `recovery_decision`, and `independent_review`.

This schema-v6 record does not itself configure identity, monitoring, alerting, backups, safety interlocks, or physical release. Keep research and vision claims at `draft_awaiting_meaning_review` with `claims_allowed=false` until a qualified human records Meaning Review in the governed source. Never describe a runbook, simulation, public replay, or single-host CI test as representative field validation.

### Dual-signed production alert delivery evidence

Use [`alert-delivery-record.template.json`](alert-delivery-record.template.json) only after a real production delivery exercise. Preserve one privacy-reviewed, redacted JSON receipt per delivered firing or resolved event under a protected evidence root. Each receipt may contain only the normalized event ID, alert/status, destination/deployment, source commit, deployed Prometheus/rule/Alertmanager config SHA-256 values, opaque rule-evaluation evidence reference, evaluation and delivery timestamps, and accepted result; the verifier rejects unlisted fields. Do not stage webhook bodies, URLs with credentials, tokens, message text, recipient lists, or personal data. Set the packet's declared environment, deployment commit, immutable image digest, exact monitoring configuration hashes, authorized destination and policy reference, and UTC delivery window. Record distinct operator/reviewer principals with `review_status: OPERATOR_REPORTED_UNVERIFIED`; a signer key does not establish a person's identity, independence, or qualification.

After freezing the packet and receipt bytes, both operator and independent reviewer sign the exact packet bytes in separate namespaces. `ssh-keygen` writes `.sig` next to the input file, so move each signature to the distinct paths used by the verifier before making the second signature:

```sh
ssh-keygen -Y sign -f /secure/alert-operator/key \
  -n worldos-production-alert-delivery-v1-operator \
  /secure/evidence/alert-delivery-record.json
mv /secure/evidence/alert-delivery-record.json.sig /secure/evidence/operator.sig
ssh-keygen -Y sign -f /secure/alert-reviewer/key \
  -n worldos-production-alert-delivery-v1-reviewer \
  /secure/evidence/alert-delivery-record.json
mv /secure/evidence/alert-delivery-record.json.sig /secure/evidence/reviewer.sig
```

Verify the packet and write a new mode-0600 report:

```sh
python3 deploy/releases/verify_alert_delivery.py \
  /secure/evidence/alert-delivery-record.json \
  --evidence-root /secure/evidence \
  --operator-signature /secure/evidence/alert-delivery-record.json.operator.sig \
  --reviewer-signature /secure/evidence/alert-delivery-record.json.reviewer.sig \
  --allowed-signers /secure/policy/alert-delivery-allowed-signers \
  --report-out /secure/evidence/alert-delivery-verification.json
sha256sum /secure/evidence/alert-delivery-record.json \
  /secure/evidence/alert-delivery-verification.json \
  /secure/policy/alert-delivery-allowed-signers
```

For release `PASS`, supply the packet, evidence root, report output, both signatures, allowlist, and allowlist digest to `validate_record.py` using its `--alert-delivery-*` options. In its signed retention block, pin the exact telemetry-retention packet SHA-256 and its immutable object-version reference. The CLI cross-checks both against the separately signature-verified telemetry-retention packet/report: deployment reference, policy, object, retention expiry, and coverage window must match, and telemetry coverage must contain the entire alert delivery window. Pin both telemetry packet/report digests and both alert packet/report digests under `checks.private_telemetry_and_alerting.evidence`. The alert verifier checks deployment commit and image digest against the release record, keeps delivery/evaluation times inside the release window, checks each receipt's declared monitoring config digests and rule-evaluation reference against the packet, verifies both signatures and exact staged receipt bytes, rejects unknown receipt fields, and refuses report overwrite. These values establish a signed operator/reviewer declaration only; rule-evaluation origin, provider truth, real destination ownership, delivery truth, human identity, independence, and qualification remain unauthenticated. The report always sets `assertions_authenticated: false`. Synthetic same-host reports cannot satisfy this production packet gate.

### Signed monitoring configuration attestation

Use [`monitoring-attestation-record.template.json`](monitoring-attestation-record.template.json) to bind the exact staged Prometheus configuration, WorldOS alert rules, and Alertmanager configuration bytes to a deployment reference, source commit, immutable image digest, observed time, and bounded validity window. Keep these bytes in a protected operator evidence root: configuration files may contain sensitive inline values. Never commit them or include them in chat or logs. The verifier emits only SHA-256 digests and a bounded report. Configure the signing principal under the governed `deployment_monitoring_attestor` role; that role value is a signed declaration and must be established separately through deployment governance.

Sign and verify the exact packet bytes:

```sh
ssh-keygen -Y sign -f /secure/deployment-attestor/key \
  -n worldos-monitoring-deployment-v1 \
  /secure/evidence/monitoring-attestation-record.json
python3 deploy/releases/verify_monitoring_attestation.py \
  /secure/evidence/monitoring-attestation-record.json \
  --evidence-root /secure/evidence/monitoring-configs \
  --signature /secure/evidence/monitoring-attestation-record.json.sig \
  --allowed-signers /secure/policy/monitoring-attestors \
  --principal deployment-attestor \
  --report-out /secure/evidence/monitoring-attestation-verification.json
sha256sum /secure/evidence/monitoring-attestation-record.json \
  /secure/evidence/monitoring-attestation-verification.json \
  /secure/policy/monitoring-attestors
```

For release `PASS`, supply these values through the `--monitoring-attestation-*` options. Pin the attestation packet and report digests under `checks.private_telemetry_and_alerting.evidence`; set the alert-delivery packet's `deployment.monitoring_attestation_packet_sha256` to the attestation packet digest. The release verifier cross-checks signer separation, deployment reference, source commit, image digest, all three config hashes, and the validity window against the alert delivery window. It does not authenticate runtime origin, deployment state, signer identity, or role qualification. The report sets `assertions_authenticated: false`; all such facts remain unverified pending authorized source-system evidence and independent review.

The release `PASS` command must also include all seven monitoring-attestation arguments (alongside the required alert-delivery arguments shown above):

```sh
  --monitoring-attestation-record /secure/evidence/monitoring-attestation-record.json \
  --monitoring-attestation-evidence-root /secure/evidence/monitoring-configs \
  --monitoring-attestation-report-out /secure/evidence/monitoring-attestation-verification.json \
  --monitoring-attestation-signature /secure/evidence/monitoring-attestation-record.json.sig \
  --monitoring-attestation-allowed-signers /secure/policy/monitoring-attestors \
  --monitoring-attestation-principal deployment-attestor \
  --monitoring-attestation-allowed-signers-sha256 GOVERNED_MONITORING_ALLOWLIST_SHA256 \
  --runtime-monitoring-observation-record /secure/evidence/runtime-monitoring-observation-record.json \
  --runtime-monitoring-observation-report-out /secure/evidence/runtime-monitoring-observation-verification.json \
  --runtime-monitoring-observation-signature /secure/evidence/runtime-monitoring-observation-record.json.sig \
  --runtime-monitoring-observation-allowed-signers /secure/policy/runtime-monitoring-observers \
  --runtime-monitoring-observation-principal runtime-observer \
  --runtime-monitoring-observation-allowed-signers-sha256 GOVERNED_RUNTIME_OBSERVER_ALLOWLIST_SHA256 \
  --monitoring-tls-report /secure/evidence/production-config-preflight.monitoring-api-tls.json \
  --runtime-monitoring-collection-report /secure/evidence/runtime-monitoring-collection.json \
  --monitoring-semantics-report /secure/evidence/monitoring-semantic-reconciliation.json
```

The release `PASS` verifier requires the exact TLS preflight report digest under `checks.private_telemetry_and_alerting.evidence`. It binds the report's deployment reference to the dual-signed alert-delivery packet, source commit and immutable image digest to the release record, and overlay/config digests to the reviewed repository files. It also checks that both named monitoring APIs require client certificates and that client/server CA digests differ. This verifies report consistency and staged configuration only: the report is operator supplied, and live endpoint identity remains `UNKNOWN` until separately collected and reviewed.

For mTLS runtime collection, add `--runtime-monitoring-collection-report` and pin its exact digest in the same private telemetry evidence list. The release gate binds it to the exact TLS preflight digest, deployment, release commit and image; requires bounded successful Prometheus and Alertmanager responses with matching peer certificate fingerprints; and confines its collection window to the declared release window. It validates response and loaded-state hashes only. The collector report is operator supplied and `assertions_authenticated` remains false; the separate signed observer packet and qualified review are still required.

### Reconcile loaded monitoring semantics

Install the pinned YAML parser and run the reconciler over the exact source bytes staged for the signed monitoring attestation plus the bounded API collection report:

```sh
python -m pip install --require-hashes -r deploy/production/monitoring-tools.lock
python3 deploy/releases/verify_monitoring_semantics.py \
  --monitoring-attestation-report /secure/evidence/monitoring-attestation-verification.json \
  --runtime-collection-report /secure/evidence/runtime-monitoring-collection.json \
  --prometheus-config /secure/evidence/monitoring-configs/prometheus.yml \
  --alert-rules /secure/evidence/monitoring-configs/alert-rules.yml \
  --alertmanager-config /secure/evidence/monitoring-configs/alertmanager.yml \
  --report-out /secure/evidence/monitoring-semantic-reconciliation.json
```

The verifier checks the exact staged file digests against the signature-verified monitoring attestation report, parses only supported safe YAML, rejects duplicate keys, recursive aliases, unsupported types, inline secret-like values, and URL user-info, then compares semantic hashes against the collector's ephemeral loaded configuration and rule projections. Prometheus 3.x process runtime fields are excluded and reviewed configuration defaults are expanded before comparison; Alertmanager status defaults are also expanded. These mappings are versioned in the verifier and covered by live disposable mTLS acceptance. The verifier writes only component hashes and match results; source config and API payloads are never copied into the report. Unsupported syntax and any mismatch fail closed. Pin the reconciliation report digest under `checks.private_telemetry_and_alerting.evidence` and supply `--monitoring-semantics-report` to the release CLI. This demonstrates semantic consistency only; it does not prove API origin, trust-root ownership, observer qualification, or human review.

### Bind signed observations to runtime monitoring state

Use [`runtime-monitoring-observation-record.template.json`](runtime-monitoring-observation-record.template.json) for an observer to report the Prometheus loaded configuration, Prometheus alert-rule, and Alertmanager loaded configuration hashes with immutable source-system references and a bounded UTC observation window. The three hashes must equal the signed deployment attestation. The observer signs the exact packet bytes:

```sh
ssh-keygen -Y sign -f /secure/runtime-observer/key \
  -n worldos-monitoring-runtime-observation-v1 \
  /secure/evidence/runtime-monitoring-observation-record.json
python3 deploy/releases/verify_runtime_monitoring_observation.py \
  /secure/evidence/runtime-monitoring-observation-record.json \
  --monitoring-attestation-report /secure/evidence/monitoring-attestation-verification.json \
  --signature /secure/evidence/runtime-monitoring-observation-record.json.sig \
  --allowed-signers /secure/policy/runtime-monitoring-observers \
  --principal runtime-observer \
  --report-out /secure/evidence/runtime-monitoring-observation-verification.json
```

For release `PASS`, provide the `--runtime-monitoring-observation-*` packet, report, signature, principal, and digest-pinned allowlist arguments. Pin both packet and report digests under `checks.private_telemetry_and_alerting.evidence`. The observation window must contain the alert delivery window, and the observer must be distinct from the config attestor, alert operator, and reviewer. The source references and signed hash claims are structurally reconciled only: the signature proves allowed-key possession and exact packet bytes, not endpoint identity, source-system truth, observer identity, role qualification, or continuous runtime state. The verification report keeps `assertions_authenticated: false`; absent authorized source-system evidence, production runtime remains `NOT_RUN`.

### Retain portable monitoring evidence outside GitHub

The CI workflow produces a deterministic monitoring evidence ZIP and keeps it as a finite 90-day GitHub Actions artifact. For retention beyond that lifetime, the deployment owner must select an approved destination, access policy, encryption/versioning controls, and retention lock. GitHub artifact retention or a local copy is not operator-managed off-host retention.

Before the GitHub artifact expires, retrieve the ZIP through the approved repository access path and verify its local contents. Create a private evidence workspace (`0700`) and initialize the operator packet; the initializer binds the exact bundle and GitHub run/artifact provenance and leaves the decision `NOT_RUN`:

```bash
install -d -m 0700 /secure/worldos/monitoring-evidence
python3 deploy/releases/monitoring_evidence_bundle.py verify \
  --bundle /secure/worldos/monitoring-evidence/monitoring-evidence.zip \
  --report-out /secure/worldos/monitoring-evidence/local-bundle-verification.json
python3 deploy/releases/verify_monitoring_evidence_retention.py init \
  --bundle /secure/worldos/monitoring-evidence/monitoring-evidence.zip \
  --record-out /secure/worldos/monitoring-evidence/retention-record.json
```

Copy that exact ZIP into the approved operator-managed destination using its governed upload process. Record the opaque provider, object, and immutable version references; exact stored digest and size; encryption, versioning, lock mode, retain-until time, minimum retention interval, and access-policy reference. Preserve privacy-reviewed provider and access-policy captures under a separate private evidence directory. Retrieve the named immutable object version into a separate empty restore directory, retain a minimized restore log, and run the verifier with both the source and retrieved ZIP:

```bash
python3 deploy/releases/verify_monitoring_evidence_retention.py verify \
  --bundle /secure/worldos/monitoring-evidence/monitoring-evidence.zip \
  --restored-bundle /secure/worldos/monitoring-evidence-restore/retrieved.zip \
  --record /secure/worldos/monitoring-evidence/retention-record.json \
  --evidence-root /secure/worldos/monitoring-evidence/provider-captures \
  --report-out /secure/worldos/monitoring-evidence/retention-verification.json
```

The verifier recomputes the bundle's source/run/artifact bindings, checks the restored ZIP bytes against the source bytes, validates declared object digest/size and the minimum retention interval, and hashes each staged capture. It rejects traversal, symlinked evidence, duplicate evidence roles, altered bytes, and mismatched provenance. A complete packet yields `READY_FOR_INDEPENDENT_REVIEW`, never `PASS`; incomplete evidence remains `NOT_RUN`. Both reports always set `offhost_retention_verified: false`, `assertions_authenticated: false`, and `reviewer_identity_verified: false`. This tool does not contact or authenticate a storage provider, prove lock or access-policy enforcement, establish the operator or reviewer identity, or establish qualification. Only a qualified human can review the exact external artifacts and update the governed release evidence. Until then, retention and release checks remain `NOT_RUN`, and research claims remain draft-only.

The reviewer may record `ACCEPT` or `REJECT` in the packet's `review` block after completing the organization's qualification and conflict checks. The reviewer principal must differ from the operator principal. Pin the exact allowed-signers file digest in the packet, then sign the exact final JSON bytes:

```bash
ssh-keygen -Y sign \
  -f /secure/worldos/review/monitoring-retention-review-key \
  -n worldos-monitoring-evidence-retention-v1 \
  /secure/worldos/monitoring-evidence/retention-record.json
```

For a signed review, also obtain a qualification-authority-signed credential based on [`reviewer-authorization-credential.template.json`](reviewer-authorization-credential.template.json). The credential binds the reviewer principal, review-signers policy digest, qualification reference and policy digest, exact `monitoring_evidence_retention` scope, and validity window. The authority signs the exact credential bytes under a separate namespace:

```bash
ssh-keygen -Y sign \
  -f /secure/worldos/qualification/authority-key \
  -n worldos-reviewer-authorization-v1 \
  /secure/worldos/review/reviewer-authorization.json
```

Also obtain a current authority status snapshot based on [`reviewer-authorization-status.template.json`](reviewer-authorization-status.template.json). Set a positive sequence, `previous_status_sha256` (null only for the genesis snapshot), `issued_utc`, `valid_until_utc` covering the review time and no more than 24 hours after issuance, and exact revoked credential IDs with their effective revocation times. Sign the snapshot under `worldos-reviewer-authorization-status-v1`. Separately govern a checkpoint based on [`reviewer-authorization-status-checkpoint.template.json`](reviewer-authorization-status-checkpoint.template.json), setting its minimum accepted sequence, current authority allowlist digest, and a validity window of no more than 24 hours covering the review time. The expected checkpoint digest must come from that external governance process. The verifier rejects status below the pinned floor, checkpoints bound to a different authority allowlist, expired checkpoints, and credentials revoked at the recorded review time. Later revocations do not rewrite historical review outcomes. The report includes exact status and checkpoint digests, IDs, sequence, and minimum sequence. Neither the pinned checkpoint digest nor signed sequence proves that the selected floor is the authority's latest status.
Also obtain a current authority status snapshot based on [`reviewer-authorization-status.template.json`](reviewer-authorization-status.template.json). Set a positive sequence, `previous_status_sha256` (null only for the genesis snapshot), `issued_utc`, `valid_until_utc` covering the review time and no more than 24 hours after issuance, and exact revoked credential IDs with their effective revocation times. Sign the snapshot under `worldos-reviewer-authorization-status-v1`. Separately govern a checkpoint based on [`reviewer-authorization-status-checkpoint.template.json`](reviewer-authorization-status-checkpoint.template.json), setting its minimum accepted sequence, `previous_checkpoint_sha256` (null only for the genesis checkpoint), current authority allowlist digest, exact status-history manifest digest, exact tip snapshot digest and tip sequence, and a validity window of no more than 24 hours covering the review time. The expected checkpoint digest must come from that external governance process. Have a separately configured checkpoint approver sign the exact checkpoint bytes with namespace `worldos-reviewer-authorization-status-checkpoint-v1`; use an approver principal distinct from the qualification authority and a separately pinned signer policy. Supply digest-pinned checkpoint and status history manifests on signed review verification and release `PASS`; the verifier rebuilds both chains and requires their tips to match the current checkpoint and status snapshot bytes and signatures exactly. The release record must pin the exact checkpoint and status history manifest digests. The verifier rejects status below the pinned floor, invalid checkpoint signatures, checkpoints bound to a different authority allowlist or status-history tip, expired checkpoints, broken history links, a decreased floor or anchored status sequence, removed or rewritten prior revocations, and credentials revoked at the recorded review time. Later revocations do not rewrite historical review outcomes. The report includes exact status and checkpoint digests, checkpoint signature and policy digests, approver principal, IDs, sequence, minimum sequence, and both history manifest digests and entry counts. The independent checkpoint anchors the supplied history package; neither signature proves that history is complete or represents the authority's actual latest state, and configured principal names do not establish real-world roles.

When advancing the floor or rotating the authority signing policy, set `previous_checkpoint_sha256` in the new checkpoint to the digest of the previously approved exact checkpoint bytes; the initial checkpoint uses `null`. Preserve each checkpoint, its detached signature, and its exact signer and authority policy digests. `verify_reviewer_checkpoint_chain.py` accepts a history manifest listing those immutable files and requires its externally governed SHA-256. It verifies the manifest digest, every predecessor link and checkpoint signature, each checkpoint and signer-policy digest pin, nondecreasing minimum sequence, and nondecreasing anchored status sequence. Each checkpoint must bind the exact status-history manifest digest and its tip snapshot digest and sequence. Run it as `python3 deploy/releases/verify_reviewer_checkpoint_chain.py HISTORY.json --manifest-sha256 GOVERNED_HISTORY_SHA256 --report-out /secure/worldos/qualification/checkpoint-history-report.json` from a private mode-0700 output directory. The report verifies the supplied chain's byte integrity and signature evidence only; it cannot prove that the history is complete, that the latest authority state is represented, or that configured principals map to independent real-world roles. Keep the generated report private and retain the evidence files under the deployment's governance process. For status history, `verify_reviewer_status_chain.py` similarly requires the externally governed manifest digest, verifies each authority signature, sequence and predecessor link, and rejects removal or rewrite of earlier revocations. Its report does not prove that the supplied status history is complete or reflects the authority's latest state.

For each new status snapshot, set `previous_status_sha256` to the digest of the exact prior snapshot bytes; genesis uses `null`. Keep each snapshot and its detached authority signature, and record the governing allowed-signers policy/principal used at that time in the history manifest. Verify the maintained history with `python3 deploy/releases/verify_reviewer_status_chain.py STATUS_HISTORY.json --manifest-sha256 GOVERNED_STATUS_HISTORY_SHA256 --report-out /secure/worldos/qualification/status-history-report.json`. Signed review verification and release `PASS` independently verify the entire manifest and require its tip to match the current status snapshot and signature. The release evidence list must pin the exact status-history manifest digest.

```bash
ssh-keygen -Y sign \
  -f /secure/worldos/qualification/authority-key \
  -n worldos-reviewer-authorization-status-v1 \
  /secure/worldos/review/reviewer-authorization-status.json
```

Use a separately governed qualification-authority allowlist and pin its SHA-256. The verifier checks that signature and all credential-to-review bindings, and requires the review time to fall inside the credential validity window. A valid credential signature shows only that a key in the supplied pinned allowlist signed these declarations. It does not authenticate the authority's standing, a real person's identity, professional qualification, reviewer independence, or conflict-free judgment.

Re-run the verifier with the detached signature, pinned allowlist, and the same principal:

```bash
python3 deploy/releases/verify_monitoring_evidence_retention.py verify \
  --bundle /secure/worldos/monitoring-evidence/monitoring-evidence.zip \
  --restored-bundle /secure/worldos/monitoring-evidence-restore/retrieved.zip \
  --record /secure/worldos/monitoring-evidence/retention-record.json \
  --evidence-root /secure/worldos/monitoring-evidence/provider-captures \
  --review-signature /secure/worldos/monitoring-evidence/retention-record.json.sig \
  --review-allowed-signers /secure/worldos/review/allowed_signers \
  --review-principal monitoring-reviewer \
  --review-allowed-signers-sha256 GOVERNED_ALLOWLIST_SHA256 \
  --reviewer-credential /secure/worldos/review/reviewer-authorization.json \
  --reviewer-credential-signature /secure/worldos/review/reviewer-authorization.json.sig \
  --reviewer-authorization-checkpoint /secure/worldos/qualification/reviewer-status-checkpoint.json \
  --reviewer-authorization-checkpoint-sha256 GOVERNED_CHECKPOINT_SHA256 \
  --reviewer-authorization-checkpoint-signature /secure/worldos/qualification/reviewer-status-checkpoint.json.sig \
  --reviewer-authorization-checkpoint-allowed-signers /secure/worldos/checkpoint-approval/allowed_signers \
  --reviewer-authorization-checkpoint-principal checkpoint-approver \
  --reviewer-authorization-checkpoint-allowed-signers-sha256 GOVERNED_CHECKPOINT_ALLOWLIST_SHA256 \
  --reviewer-authorization-checkpoint-history /secure/worldos/qualification/reviewer-checkpoint-history.json \
  --reviewer-authorization-checkpoint-history-sha256 GOVERNED_CHECKPOINT_HISTORY_SHA256 \
  --reviewer-authorization-status-history /secure/worldos/qualification/reviewer-status-history.json \
  --reviewer-authorization-status-history-sha256 GOVERNED_STATUS_HISTORY_SHA256 \
  --reviewer-authorization-status /secure/worldos/review/reviewer-authorization-status.json \
  --reviewer-authorization-status-signature /secure/worldos/review/reviewer-authorization-status.json.sig \
  --qualification-authority-allowed-signers /secure/worldos/qualification/authority_allowed_signers \
  --qualification-authority-principal qualification-authority \
  --qualification-authority-allowed-signers-sha256 GOVERNED_AUTHORITY_ALLOWLIST_SHA256 \
  --report-out /secure/worldos/monitoring-evidence/signed-retention-verification.json
```

A signed review with a matching authorization credential, status snapshot and its linked history, checkpoint and its linked history can produce only `SIGNED_REVIEW_ASSERTION_BOUND` or `SIGNED_REJECTION_ASSERTION_BOUND`. The verifier reports exact credential, checkpoint, checkpoint-signature, status, and signer-policy digests, the configured checkpoint approver principal, the signed sequence, and minimum sequence while keeping `reviewer_identity_verified: false`, `reviewer_qualification_verified: false`, `assertions_authenticated: false`, and `offhost_retention_verified: false`. The checkpoint's expected digest and governance remain operator-supplied. These inputs do not prove a person's identity, qualification, role separation, or the authority's actual latest state. Conflict-check references remain signed assertions. No signature upgrades a release check or research claim.
