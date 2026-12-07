# Consented, representative physical evidence protocol

This protocol prepares a partner team to collect physical task outcomes that can support a bounded WorldOS decision. It is not a study approval, consent instrument, storage service, or evidence that any field trial has run. Do not upload raw media or personal data to the WorldOS API: `/api/v1/episodes` accepts metadata and opaque references only.

## Verify source bytes in the partner's store

`verify_source_files.py` reads source files without modifying them under an explicitly selected evidence root and compares their bytes with a metadata-only source manifest. It rejects duplicate JSON keys, unknown fields, duplicate paths/references, path traversal, symlinks, and manifests larger than 16 MiB. Its deterministic receipt contains only opaque references, SHA-256 digests, byte counts, and a scope statement; it does not include file paths or source contents. The generic v1 receipt is unsigned. For an episode-linked audit, use the v2 form with an `episode_binding` object that repeats the exact episode metadata returned by WorldOS (site, task, episode, physical run, policy, setup, sampling-frame reference, recording timestamp, and paired study/trial references). The verifier carries these fields into a v2 receipt; `audit_episode_receipt_link.py` rejects any mismatch against the saved episode response. Sign the exact receipt bytes with the configured detached-signature workflow below. The equality check establishes metadata consistency only; it does not validate that the sampling frame is representative or that the API response is authentic. Keep the receipt with verifier identity, verification time, immutable object version, and access/consent references in the partner's governed system.

Create a manifest outside the WorldOS repository and outside any media upload path:

```json
{
  "schema": "worldos-field-evidence-source-manifest/v1",
  "files": [
    {
      "reference": "opaque-run-001",
      "path": "runs/run-001/video.mp4",
      "sha256": "<64 lowercase hex characters computed from the approved object>"
    }
  ]
}
```

Run the verifier against a read-only local mount or approved local copy of the partner store:

```bash
python3 deploy/field-evidence/verify_source_files.py \
  --create /secure/governed/receipts/source-verification.json \
  --manifest /secure/governed/source-manifest.json \
  --root /mnt/approved-evidence

# Recheck later against the same manifest and source bytes.
python3 deploy/field-evidence/verify_source_files.py \
  --verify /secure/governed/receipts/source-verification.json \
  --manifest /secure/governed/source-manifest.json \
  --root /mnt/approved-evidence
```

Use each receipt's opaque `reference` to map it to the corresponding physical run in the partner's governed system, and compare its digest with the `source_episode_sha256` submitted in the metadata-only WorldOS episode manifest. For the v2 episode audit, the response exposes the frozen binding metadata so the local verifier can compare every field directly. The episode intake form can record an optional study/trial reference pair and three optional receipt-link fields: the governed receipt reference, the receipt file's SHA-256, and the source SHA-256 claimed by the receipt. The API requires the study/trial references together and checks them against the exact picking or pilot observation context when linked. It requires all three receipt fields together and checks that the claimed source SHA-256 equals the episode hash. It stores them with `REFERENCE_RECORDED_UNVERIFIED` and `NOT_FETCHED` statuses; observation binding carries the same statuses. Keep the receipt and mapping in the partner system; do not send the local source manifest or file paths to the WorldOS API. This link records an operator assertion only. To cross-check a saved metadata-only episode response, local receipt, source manifest, and source bytes without contacting WorldOS, use `audit_episode_receipt_link.py` on the partner machine:

Sign the exact receipt bytes with a partner-controlled OpenSSH key under a dedicated namespace, then preserve its detached signature and a separately governed allowed-signers policy:

```bash
ssh-keygen -Y sign \
  -f /secure/governed/keys/source-verifier-key \
  -n worldos-field-evidence-source-verification-v1 \
  /secure/governed/receipts/source-verification.json
sha256sum /secure/governed/keys/source-verification-allowed_signers

python3 deploy/field-evidence/audit_episode_receipt_link.py \
  --create /secure/governed/receipts/episode-link-audit.json \
  --episode /secure/governed/exports/episode-response.json \
  --receipt /secure/governed/receipts/source-verification.json \
  --manifest /secure/governed/source-manifest.json \
  --root /mnt/approved-evidence \
  --signature /secure/governed/receipts/source-verification.json.sig \
  --allowed-signers /secure/governed/keys/source-verification-allowed_signers \
  --principal partner-source-verifier \
  --allowed-signers-sha256 GOVERNED_SOURCE_VERIFIER_ALLOWLIST_SHA256 \
  --auditor-signing-key /secure/governed/keys/episode-audit-key \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256

# Recompute the cross-check later and compare it with the saved report.
python3 deploy/field-evidence/audit_episode_receipt_link.py \
  --verify /secure/governed/receipts/episode-link-audit.json \
  --episode /secure/governed/exports/episode-response.json \
  --receipt /secure/governed/receipts/source-verification.json \
  --manifest /secure/governed/source-manifest.json \
  --root /mnt/approved-evidence \
  --signature /secure/governed/receipts/source-verification.json.sig \
  --allowed-signers /secure/governed/keys/source-verification-allowed_signers \
  --principal partner-source-verifier \
  --allowed-signers-sha256 GOVERNED_SOURCE_VERIFIER_ALLOWLIST_SHA256 \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256
```

The audit report carries a detached OpenSSH attestation over its canonical JSON content in the `auditor_attestation` field. Creating a report requires the private auditor key and the matching public allowed-signers policy; the CLI verifies the new signature against that policy before writing the report. Rechecking a saved report uses only the public allowed-signers policy and does not require access to the private key. Trial and pilot index builders, reconciliation, and pilot-bundle verification also verify the attestation against the configured auditor principal and pinned policy digest.

Create audit reports only in an existing mode-0700 directory. The CLI creates the output with mode 0600, refuses to follow a symlink or overwrite any existing path, and leaves an existing report untouched on collision. Keep the directory and report inside the partner's governed evidence boundary.

Auditor report creation also requires the signing key to be an owned regular file with owner-only permissions. The signer reads a bounded key snapshot without following symlinks and stages that snapshot in a private temporary directory for OpenSSH. This is local key-file protection; use partner-managed custody and rotation controls for production signing.

The signing-key snapshot checks the file identity, size, modification time, and change time before and after reading. A key changed during capture is rejected before OpenSSH sees it.

The audit CLI and source-manifest verifier open JSON inputs through descriptor-relative path walks that reject symlinks in every path component. Reads are bounded and compare file identity, size, and change times before and after capture; a file changed during reading fails closed. Pipes, sockets, directories, and other non-regular inputs are never read as evidence.

The trial and pilot ledger exporters, audit-index builders, trial reconciliation CLI, and pilot-bundle report writer use the same bounded no-follow input reads and private exclusive output creation. Save these derived artifacts only under an existing directory owned by the current user with mode 0700 or stricter; new files use mode 0600, and existing targets are preserved on collision. These local filesystem controls do not prove who supplied the inputs, their provenance, or the truth and representativeness of any physical outcome.

Private exclusive writes use a random mode-0600 temporary file in the validated output directory. The helper flushes and synchronizes its bytes, atomically publishes the completed inode with a no-overwrite hard link, removes the temporary name, and synchronizes the directory. A crash before publication cannot leave a truncated final artifact; it may leave a private temporary file that an operator can identify by the `.worldos-artifact-*.tmp` name. If writing or synchronization fails, the helper checks that each output name still identifies the inode it created, then attempts cleanup and a directory sync. Failure cleanup is best effort when the filesystem reports further I/O errors. These controls improve crash consistency on filesystems that honor `fsync`; they do not guarantee persistence through hardware, storage-controller, or remote-filesystem failures.

To inventory possible leftovers after an abrupt process stop, run `python3 deploy/field-evidence/inspect_private_artifact_temps.py --directory /secure/governed/receipts --minimum-age-seconds 3600`. The command requires an owned mode-0700 directory, reads only matching staging-file metadata without following symlinks, and emits JSON with `STALE_CANDIDATE`, `RECENT`, or `UNSAFE` status. It reports at most 1,000 findings by default; use `--max-entries` (up to 10,000) to change the cap, and check `truncated` before treating the report as a full inventory. It never deletes files. A stale candidate may belong to a slow or paused writer; inspect the owning process and artifact workflow before removing anything. The inventory does not prove a process crashed or that a file is safe to delete.

The picking-frame exporter and receipt/auditor signature verifiers also read saved responses, signatures, and allowed-signers policies through bounded stable file descriptors. Signature and policy bytes are staged into a private temporary directory before OpenSSH verification, binding the checked bytes to the verification step. Keep signer policies and source receipts in the governed partner store; these checks do not prove a key owner's real-world identity or authorization.

Picking frame and assignment outputs are also created through the same private exclusive writer. If the second output cannot be created, cleanup of the first output is anchored to its validated private parent directory. If cleanup or its directory sync also fails, the exporter preserves the original second-output error and emits a separate cleanup warning; inspect the private output directory before retrying.

The audit requires the API response to retain its explicit unverified/not-fetched statuses, binds the exact local receipt bytes to the recorded receipt digest, verifies the detached signature against the pinned allowlist and principal, reruns source-byte verification, and checks for exactly one matching source digest. Its deterministic v3 report contains a required auditor attestation and no local file paths or source content, carries the checked episode binding, and labels its result `LOCALLY_RECOMPUTED_AND_SIGNATURE_VERIFIED_CONFIGURED_KEY`. This verifies configured-key possession and exact receipt bytes only; configured principal strings do not establish real identities or roles. The response, receipt, and allowlist can still be supplied or governed incorrectly, and the tool does not authenticate WorldOS, a governed reference, source origin, immutable storage, consent/privacy/retention, or sampling representativeness. Keep the output inside the partner's governed boundary. The API continues to report `OPERATOR_SUPPLIED_UNVERIFIED` and `NOT_FETCHED`; neither the signature nor audit upgrades trust or establishes field evidence.

## Reconcile the frozen trial frame offline

`reconcile_trial_frame.py` checks that a study's stratum targets, frozen assignments, and trial-status ledger agree. The metadata-only inputs use opaque study, stratum, and trial references:

- A frame declares the protocol SHA-256 and each stratum's `target_evaluable_trials`.
- The frozen assignment file binds to the exact frame bytes and assigns every planned opaque trial reference to one declared stratum. Assigned count must meet or exceed that stratum's target.
- The trial ledger binds to the exact assignment bytes and gives each assigned trial one status: `COMPLETED`, `FAILED`, `ABORTED`, `MISSING`, or `EXCLUDED`.

For a saved `GET /api/v1/picking/studies/{study_id}` response, `export_picking_trial_frame.py` creates the frame and assignment files without manually copying trial IDs. It treats each frozen setup as a finite stratum with two planned trials (one incumbent and one candidate), hashes the canonical saved study object as the protocol reference, and binds assignments to the exact frame bytes. It recomputes the API trial IDs from the frozen study digest, condition position, and role, and rejects duplicate IDs/setups, missing pairs, and revision/role mismatches.

```bash
python3 deploy/field-evidence/export_picking_trial_frame.py \
  --study-response /secure/governed/study/picking-study-response.json \
  --frame /secure/governed/study/frozen-frame.json \
  --assignments /secure/governed/study/frozen-assignments.json
```

The exporter fails rather than overwriting outputs. Its summary is unsigned and the saved API response can be forged; retain it within the partner's governed boundary. Setup strata only reconcile the finite frozen checklist; they do not define representative site/task sampling or support population claims.

After generating a deterministic reconciliation report, an operator can seal the complete trial chain. Supply the same auditor policy and digest used to verify every episode-audit report. The partner signing key must be an owned private file; the output directory must already exist, be owned by the operator, and have mode `0700`. Output creation is private and refuses overwrites:

```bash
python3 deploy/field-evidence/seal_trial_evidence_bundle.py \
  --frame /secure/governed/study/frozen-frame.json \
  --assignments /secure/governed/study/frozen-assignments.json \
  --ledger /secure/governed/study/trial-ledger.json \
  --report /secure/governed/study/trial-reconciliation.json \
  --episode-audit-index /secure/governed/study/episode-audit-index.json \
  --audit-root /secure/governed/study/episode-audits \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --principal partner-evidence \
  --signing-key /secure/governed/keys/partner-ed25519 \
  --seal-out /secure/governed/study/trial-bundle-seal.json \
  --report-out /secure/governed/study/trial-bundle-verification.json

python3 deploy/field-evidence/seal_trial_evidence_bundle.py \
  --frame /secure/governed/study/frozen-frame.json \
  --assignments /secure/governed/study/frozen-assignments.json \
  --ledger /secure/governed/study/trial-ledger.json \
  --report /secure/governed/study/trial-reconciliation.json \
  --episode-audit-index /secure/governed/study/episode-audit-index.json \
  --audit-root /secure/governed/study/episode-audits \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --principal partner-evidence \
  --seal /secure/governed/study/trial-bundle-seal.json \
  --allowed-signers /secure/governed/keys/allowed_signers \
  --allowed-signers-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256
```

Verification recomputes the frame, assignments, trial ledger, reconciliation report, and episode-audit index and checks current audit report bytes before checking the seal signature against the pinned partner policy. `PASS` requires the target count to be met and every evaluable trial linked to a passing signed local episode audit; otherwise the internally consistent packet is `INCOMPLETE` (exit code 2). The signature binds exact bytes and proves configured-key possession only. It does not authenticate signer identity, WorldOS, source origin, physical outcome truth, consent, privacy, retention, or representative sampling. An incomplete packet may be sealed for preservation, but verification continues to report `INCOMPLETE`.

## Export and replay a portable sealed trial archive

After sealing, package the exact trial inputs, audit index and reports, both public signer policies, and the seal into a deterministic ZIP for transfer to a separate partner system. The auditor policy digest and bundle signer policy digest must be obtained from the partner's governed configuration. The output is created privately and is never overwritten:

```bash
python3 deploy/field-evidence/trial_evidence_archive.py \
  --frame /secure/governed/study/frozen-frame.json \
  --assignments /secure/governed/study/frozen-assignments.json \
  --ledger /secure/governed/study/trial-ledger.json \
  --reconciliation /secure/governed/study/trial-reconciliation.json \
  --audit-index /secure/governed/study/episode-audit-index.json \
  --audit-root /secure/governed/study/episode-audits \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --seal /secure/governed/study/trial-bundle-seal.json \
  --seal-allowed-signers /secure/governed/keys/allowed_signers \
  --seal-principal partner-evidence \
  --seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256 \
  --archive-out /secure/governed/study/trial-evidence-archive.zip

python3 deploy/field-evidence/trial_evidence_archive.py \
  --verify-archive /secure/governed/study/trial-evidence-archive.zip \
  --expected-auditor-principal partner-source-auditor \
  --expected-auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --expected-seal-principal partner-evidence \
  --expected-seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256 \
  --report-out /secure/governed/study/trial-evidence-archive-verification.json
```

Replay requires principal names and policy digest pins supplied from the partner's governed configuration, independently of the archive. It checks the exact archive inventory and digests, rebuilds the trial chain in a private temporary directory, re-verifies every episode-audit attestation and the bundle seal, then emits a deterministic report. The archive has bounded member and total sizes and rejects duplicate, reordered, compressed, symlink, traversal, or digest-mismatched members. `PASS` remains an internal consistency result; it does not prove who signed, where source data originated, whether physical outcomes are true or representative, or whether the archive has been retained off-host. Keep the policies and archive in the partner's governed evidence boundary; CI fixtures are synthetic.

## Prepare a field archive retention and restore handoff

The retention helper initializes a `NOT_RUN` record from a trial archive that replays under the four caller-pinned signer principals and policies; the generated structure is documented in [`trial-archive-retention-record.template.json`](trial-archive-retention-record.template.json). After the partner stores the archive, restores its exact immutable version to a separate target, and captures minimized provider, access-policy, and restore evidence, fill the record's destination, protection, policy, restore, operator, and evidence fields. Keep those captures in an existing private mode-0700 directory and use relative file paths:

```bash
python3 deploy/field-evidence/trial_archive_retention.py \
  --initialize \
  --archive /secure/governed/study/trial-evidence-archive.zip \
  --record /secure/governed/study/trial-archive-retention.json \
  --auditor-principal partner-source-auditor \
  --auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --seal-principal partner-evidence \
  --seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256

python3 deploy/field-evidence/trial_archive_retention.py \
  --archive /secure/governed/study/trial-evidence-archive.zip \
  --restored-archive /secure/governed/study/restore/trial-evidence-archive.zip \
  --record /secure/governed/study/trial-archive-retention.json \
  --evidence-root /secure/governed/study/retention-captures \
  --report-out /secure/governed/study/trial-archive-retention-report.json \
  --auditor-principal partner-source-auditor \
  --auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --seal-principal partner-evidence \
  --seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256
```

The verifier replays both source and retrieved archives, compares their exact bytes, checks the declared version, protection window, and capture digests, and emits `READY_FOR_INDEPENDENT_REVIEW` only when the handoff fields are complete. The captures and record remain operator-supplied assertions. Even a ready report sets provider authenticity, off-host retention, operator identity, reviewer identity, and physical-evidence authenticity to false; it is not a storage-provider check or a qualified human review. Incomplete records remain `NOT_RUN`.

## Sign an independent review decision for a retention handoff or S3 recheck

Once the retention verifier or second-profile S3 recheck emits `READY_FOR_INDEPENDENT_REVIEW`, an authorized reviewer can sign an `ACCEPT` or `HOLD` receipt that pins the exact report bytes. Retention reports use review schema v1; S3 recheck reports use schema v2 and a separate OpenSSH namespace. Keep the review key and reviewer allowlist in the governed review boundary. Pin the allowlist digest independently when verifying:

```bash
python3 deploy/field-evidence/trial_archive_review.py create \
  --report /secure/governed/study/trial-archive-retention-report.json \
  --output /secure/governed/study/trial-archive-review.json \
  --key /secure/governed/keys/retention-reviewer-key \
  --principal independent-reviewer \
  --policy-sha256 GOVERNED_RETENTION_REVIEWERS_SHA256 \
  --decision ACCEPT \
  --observed-utc 2026-12-07T12:00:00Z \
  --qualification-ref governed-qualification-record-ref \
  --rationale-ref governed-review-notes-ref

python3 deploy/field-evidence/trial_archive_review.py verify \
  --report /secure/governed/study/trial-archive-retention-report.json \
  --review /secure/governed/study/trial-archive-review.json \
  --allowed-signers /secure/governed/keys/retention-reviewers \
  --principal independent-reviewer \
  --policy-sha256 GOVERNED_RETENTION_REVIEWERS_SHA256
```

For the comparison report from `--recheck-capture`, pass that report as `--report` to both commands; the receipt uses `subject_report_sha256` and schema v2 to identify and bind the S3 recheck report.

The verifier rejects non-ready reports, changed report bytes, policy mismatches, and invalid signatures. The receipt binds an operator-supplied reviewer decision and references only. `signature_verified` means the signature matched the caller-pinned key policy; real reviewer identity, qualification, independence, provider behavior, off-host retention, and the truth of assertions remain unverified. An `ACCEPT` is not authorization to enable claims or treat field outcomes as established.

An `ACCEPT` can additionally bind a signed qualification-policy digest in review schema v3. Create that receipt by passing `--qualification-policy-sha256 QUALIFICATION_POLICY_SHA256` to the `create` command. To verify it against the platform's reviewer credential and current status/checkpoint chain, use `verify_authorized_trial_archive_review.py` with the same archive, capture, report, reviewer policy, and trust pins, plus:

```text
--credential /secure/governed/review/reviewer-credential.json
--credential-signature /secure/governed/review/reviewer-credential.json.sig
--authority-allowed-signers /secure/governed/keys/qualification-authority
--authority-principal qualification-authority
--authority-allowed-signers-sha256 AUTHORITY_POLICY_SHA256
--checkpoint /secure/governed/review/status-checkpoint.json
--checkpoint-sha256 CHECKPOINT_SHA256
--checkpoint-signature /secure/governed/review/status-checkpoint.json.sig
--checkpoint-allowed-signers /secure/governed/keys/checkpoint-approvers
--checkpoint-principal checkpoint-approver
--checkpoint-allowed-signers-sha256 CHECKPOINT_POLICY_SHA256
--checkpoint-history /secure/governed/review/checkpoint-history.json
--checkpoint-history-sha256 CHECKPOINT_HISTORY_SHA256
--status-history /secure/governed/review/status-history.json
--status-history-sha256 STATUS_HISTORY_SHA256
--status /secure/governed/review/reviewer-status.json
--status-signature /secure/governed/review/reviewer-status.json.sig
```

The credential must bind the signed reviewer principal and policy, qualification reference and policy digest, review time, and exact `trial_archive_s3_recheck_review` scope. Verification requires the current signed status snapshot and its separately signed checkpoint histories. The report can say `reviewer_scope_authorized=true` and `reviewer_authorization_credential_signature_verified=true`; it still sets `reviewer_identity_verified=false` and `reviewer_qualification_verified=false`, because the signatures establish configured-key possession and status-chain consistency rather than a person's identity or professional qualification.

To verify the two saved S3 captures, exact comparison report, reviewer signature, and reviewer policy as one offline packet, run:

```bash
python3 deploy/field-evidence/verify_trial_archive_recheck_review.py \
  --archive /secure/governed/study/trial-evidence-archive.zip \
  --capture-dir /secure/governed/study/s3-capture-2026-12-07 \
  --recheck-dir /secure/governed/study/s3-recheck-2026-12-08 \
  --recheck-report /secure/governed/study/s3-recheck-2026-12-08-report.json \
  --review /secure/governed/study/s3-recheck-review.json \
  --allowed-signers /secure/governed/keys/retention-reviewers \
  --reviewer-principal independent-reviewer \
  --reviewer-policy-sha256 GOVERNED_RETENTION_REVIEWERS_SHA256 \
  --auditor-principal partner-source-auditor \
  --auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --seal-principal partner-evidence \
  --seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256
```

This command makes no AWS requests and rejects changed captures, report bytes, review bytes, or caller-pinned policy. Its packet decision is the signed `ACCEPT` or `HOLD`; all identity, qualification, independence, provider-authenticity, and assertion-truth flags remain false.

Export the verified inputs and the deterministic verification report as one portable, no-overwrite ZIP:

```bash
python3 deploy/field-evidence/trial_archive_recheck_bundle.py create \
  --archive /secure/governed/study/trial-evidence-archive.zip \
  --capture-dir /secure/governed/study/s3-capture-2026-12-07 \
  --recheck-dir /secure/governed/study/s3-recheck-2026-12-08 \
  --recheck-report /secure/governed/study/s3-recheck-2026-12-08-report.json \
  --review /secure/governed/study/s3-recheck-review.json \
  --allowed-signers /secure/governed/keys/retention-reviewers \
  --output /secure/governed/study/s3-recheck-review-bundle.zip \
  --auditor-principal partner-source-auditor \
  --auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --seal-principal partner-evidence \
  --seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256 \
  --reviewer-principal independent-reviewer \
  --reviewer-policy-sha256 GOVERNED_RETENTION_REVIEWERS_SHA256
```

On the receiving system, use `trial_archive_recheck_bundle.py verify --bundle /secure/governed/study/s3-recheck-review-bundle.zip` with the same six caller-pinned principals and policy digests. The verifier checks a fixed member inventory, deterministic manifest digests, ZIP paths and file types, then replays the S3 captures and signed review from a private temporary directory. For review schema v3, create and verify the bundle with the complete authorization chain options documented above for `verify_authorized_trial_archive_review.py`; the chain and every file referenced by its status/checkpoint histories are included in the portable bundle. The histories use separate bundle directories so each retains its own relative filenames and exact digest. A v3 review without the complete chain is rejected. Scope authorization still does not verify real-world identity or professional qualification. The bundle is unencrypted and can contain account and provider metadata; keep it inside governed protected storage and encrypt it before any transfer. A successful replay is still consistency and configured-key verification only; it does not establish real-world identity, qualification, provider behavior, or off-host custody.

### Capture an exact trial archive from AWS S3

`capture_trial_archive_aws_s3.py` can query a versioned S3 object and restore its exact bytes into a new private evidence directory. It uses AWS CLI read operations for caller identity, the exact object version, Object Lock, encryption/KMS, versioning, public-access controls, bucket policy status, ACL, and `GetObject`. The configured identity needs the corresponding read-only AWS actions; do not grant upload, delete, or retention mutation permissions for this capture. Example:

```bash
python3 deploy/field-evidence/capture_trial_archive_aws_s3.py \
  --archive /secure/governed/study/trial-evidence-archive.zip \
  --output-dir /secure/governed/study/s3-capture-2026-12-07 \
  --bucket worldos-trial-evidence \
  --key field/study-001.zip \
  --version-id S3_OBJECT_VERSION_ID \
  --profile trial-archive-operator \
  --region us-east-1 \
  --auditor-principal partner-source-auditor \
  --auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --seal-principal partner-evidence \
  --seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256
```

The command verifies the source archive with caller-pinned trial signer policies, captures the version-pinned S3 responses, retrieves and replays that exact object version, and creates the retention record and `READY_FOR_INDEPENDENT_REVIEW` report. It refuses an existing output directory. Preserve the complete directory in the governed review system, then use the signed review workflow above. The AWS CLI response bytes and STS ARN are locally captured operator evidence, not AWS-signed evidence; `provider_authenticity_verified`, `offhost_retention_verified`, reviewer identity, qualification, and claim eligibility remain false. Synthetic CLI tests do not exercise AWS or establish a real bucket, account, or retention state.

Recheck the saved packet later without AWS credentials or network access:

```bash
python3 deploy/field-evidence/capture_trial_archive_aws_s3.py \
  --verify-capture \
  --archive /secure/governed/study/trial-evidence-archive.zip \
  --capture-dir /secure/governed/study/s3-capture-2026-12-07 \
  --auditor-principal partner-source-auditor \
  --auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --seal-principal partner-evidence \
  --seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256
```

Offline replay rechecks each saved response's shape and cross-bindings, the exact evidence-file digests in the retention record, the captured retention window as of the original query time, and the retrieved archive bytes/signatures. Its report explicitly says `provider_queried=false`; it establishes saved-packet consistency only and cannot prove that AWS returned those bytes or that the object remains retained.

An operator can also query the same immutable version through a second AWS CLI profile and preserve a comparison report:

```bash
python3 deploy/field-evidence/capture_trial_archive_aws_s3.py \
  --recheck-capture \
  --archive /secure/governed/study/trial-evidence-archive.zip \
  --capture-dir /secure/governed/study/s3-capture-2026-12-07 \
  --recheck-output-dir /secure/governed/study/s3-recheck-2026-12-08 \
  --recheck-profile independent-retention-reviewer \
  --report-out /secure/governed/study/s3-recheck-2026-12-08-report.json \
  --auditor-principal partner-source-auditor \
  --auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --seal-principal partner-evidence \
  --seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256
```

The recheck requires a distinct profile reference and observed caller ARN, keeps the source archive, object version, and region fixed, and compares object protection, access policy, and restored bytes. The signed reviewer workflow can evaluate the comparison report with the saved capture packets. A distinct profile name and ARN are still operator-supplied claims; neither the recheck nor its signature authenticates separate human or account ownership, provider response bytes, or reviewer qualification.

Replay both preserved packets and confirm the exact comparison report later without credentials or AWS calls:

```bash
python3 deploy/field-evidence/capture_trial_archive_aws_s3.py \
  --verify-recheck-capture \
  --archive /secure/governed/study/trial-evidence-archive.zip \
  --capture-dir /secure/governed/study/s3-capture-2026-12-07 \
  --recheck-output-dir /secure/governed/study/s3-recheck-2026-12-08 \
  --report-out /secure/governed/study/s3-recheck-2026-12-08-report.json \
  --auditor-principal partner-source-auditor \
  --auditor-policy-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --seal-principal partner-evidence \
  --seal-policy-sha256 GOVERNED_PARTNER_EVIDENCE_ALLOWLIST_SHA256
```

Offline replay recomputes both capture reports, compares the same-version responses and exact restored archive bytes, and byte-matches the saved comparison report. Its verification report explicitly says `provider_queried=false`; provider responses and caller identity remain unauthenticated, and a saved comparison report is not a fresh request.

## Audit a frozen pilot field sample offline

After the comparison arms are complete and a pilot report receipt has been sealed, save the exact response from `GET /api/v1/picking/pilots/{pilot_id}/receipts/{receipt_id}` inside the partner's governed evidence boundary. Export the sampled run references, mapping each opportunity to its saved observation or leaving it explicitly `MISSING`:

```bash
python3 deploy/field-evidence/export_pilot_field_ledger.py \
  --create \
  --receipt /secure/governed/pilot/pilot-report-receipt.json \
  --output /secure/governed/pilot/pilot-field-ledger.json

python3 deploy/field-evidence/export_pilot_field_ledger.py \
  --verify /secure/governed/pilot/pilot-field-ledger.json \
  --receipt /secure/governed/pilot/pilot-report-receipt.json
```

Before submitting a pilot, a frame custodian can sign a digest-only description of the pilot's sampling scope. Save the exact `POST /api/v1/picking/pilots` JSON body as `pilot-protocol.json`, then create the attestation under a separately managed OpenSSH key and policy:

```sh
python3 deploy/field-evidence/pilot_frame_attestation.py \
  --protocol /secure/governed/pilot/pilot-protocol.json \
  --key /secure/governed/keys/pilot-frame-custodian \
  --principal pilot-frame-custodian \
  --allowed-signers-sha256 '<out-of-band allowed-signers SHA-256>' \
  --output /secure/governed/pilot/pilot-frame-attestation.json
```

The signed scope binds the pilot key, frame-source reference, batch templates, sites/task families, ordered-frame digests and sizes, and effective sample sizes. Keep the attestation and exact request inside the partner's governed system. To include the signature check in the offline ledger, pass all four frame options on both `--create` and `--verify`:

```sh
python3 deploy/field-evidence/export_pilot_field_ledger.py \
  --create \
  --receipt /secure/governed/pilot/pilot-report-receipt.json \
  --frame-attestation /secure/governed/pilot/pilot-frame-attestation.json \
  --frame-allowed-signers /secure/governed/keys/pilot-frame-allowed_signers \
  --frame-principal pilot-frame-custodian \
  --frame-allowed-signers-sha256 '<out-of-band allowed-signers SHA-256>' \
  --output /secure/governed/pilot/pilot-field-ledger.json

python3 deploy/field-evidence/export_pilot_field_ledger.py \
  --verify /secure/governed/pilot/pilot-field-ledger.json \
  --receipt /secure/governed/pilot/pilot-report-receipt.json \
  --frame-attestation /secure/governed/pilot/pilot-frame-attestation.json \
  --frame-allowed-signers /secure/governed/keys/pilot-frame-allowed_signers \
  --frame-principal pilot-frame-custodian \
  --frame-allowed-signers-sha256 '<out-of-band allowed-signers SHA-256>'
```

OpenSSH verification confirms configured-key possession over matching scope bytes only. The ledger records the attestation and signer-policy digests, while signer identity, signature time, frame-source truth, frame completeness, and representativeness stay false. To timestamp the exact signed file, create an RFC 3161 query and retain the exact query, response, and caller-pinned TSA certificate in the governed evidence boundary:

```sh
umask 077
openssl ts -query -data /secure/governed/pilot/pilot-frame-attestation.json -sha256 -cert \\
  -out /secure/governed/pilot/pilot-frame.tsq
# Submit pilot-frame.tsq to the governed TSA and save its RFC 3161 response as pilot-frame.tsr.
```

Pass all timestamp inputs and out-of-band SHA-256 pins on both ledger creation and verification using `--frame-timestamp-token`, `--frame-timestamp-tsa-certificate`, `--frame-timestamp-tsa-certificate-sha256`, `--frame-timestamp-request`, and `--frame-timestamp-request-sha256`. Timestamped evidence produces ledger schema v3; indexes accept v1, v2, and v3. The exporter checks the token over the exact attestation bytes, verifies the exact saved request including its nonce, and records the token generation time and a comparison to the pilot's reported `frozen_at` only when that value parses as a timezone-aware timestamp. That comparison is against an unsigned reported time. It does not authenticate the pilot freeze time, TSA identity or clock quality, signer identity, frame-source truth, frame completeness, or representativeness. The timestamp does not replace an independent audit of the source register.

The exporter emits pilot field ledger schema v2. Its verifier still accepts historical v1 ledgers, including the original shape and the later shape that recorded deterministic sample replay. When verifying an old v1 ledger, do not supply frame-attestation options; signed frame evidence requires a v2 ledger so its digests are recorded.

The ledger checks the report and receipt digests, including the API's per-baseline and per-stratum comparison summary when present. It independently recomputes pooled and per-stratum misses, denominators, miss rates, eligibility, arm cost totals, physical hours, savings, target status, pair counts, unnecessary holds, hold denominators/rates, and weighted loss from recomputed field verdicts, arm actions, and result rows, then rejects summaries that disagree. Before scoring, it derives each observation's failure from measured fields and intervention status, recomputes failure counts, finite field-rate bounds, `HOLD`/`RELEASE`/`UNKNOWN`, and collection completion from the frozen sample, protocol threshold, and arm actions, and rejects saved values that disagree. Version 2 pilot reports require a SHA-256 ranked draw bound to the frozen protocol, batch, and ordered frame; the disclosed seed lets this exporter replay and check the saved sample and selected indices. A version 2 report cannot omit that provenance, while version 1 reports remain exportable as legacy with `NOT_AVAILABLE_LEGACY_REPORT`. The ledger marks `DETERMINISTIC_DRAW_REPRODUCED_RANDOMNESS_UNVERIFIED`: a public saved seed does not prove seed custody, external frame freeze, frame completeness, or protection against selection manipulation. This is a consistency check, not evidence of representative random sampling.

The exporter requires the complete known observation, field-audit, score-card, and comparison field sets, rejecting unrecognized or omitted summary fields. Result jobs may contain only the documented frozen-job, audit, and result fields; their result map must have exactly the WorldOS, Checklist, and Frozen gap strategies, and each arm result rejects unknown fields. Older receipts without the comparison field remain supported when their derivable score and target fields reconcile; eligibility is recomputed from saved jobs even when its summary was not stored. The exporter also matches each result job to its frozen protocol batch and accounts for every drawn sample reference. For API observations, it matches any recorded pilot ID, candidate revision, and basis to the frozen pilot. When a nested `observation_id` and `sha256` are present, it recomputes the content address from the recorded measurement inputs and outputs and rejects a mismatch; legacy records that omit both identity fields remain supported. It then binds the canonical observation digest and carries episode-manifest and source-verification status fields forward without upgrading them. When a status field is present, the exporter accepts only the API-emitted unverified value set and rejects unknown or upgraded values; legacy observations may continue to omit those optional fields. It also checks that a recorded-receipt status has all three reference fields and the claimed source digest matches, that a not-provided status has no receipt references, and that manifest-binding and field-validation statuses agree with their manifest references. Keep the receipt and ledger with the partner's source audit reports. The saved API response is unsigned and operator supplied: recalculation proves internal consistency only; it does not authenticate its author, the run reference, source bytes, physical outcome, consent/privacy/retention, or sampling frame. Missing and unlinked evidence remain visible; CI uses synthetic fixtures only.

Build a deterministic index from the pilot ledger and local episode/source audit reports:

Use the auditor public-key policy and exact policy digest used when the audit report was signed. Keep the corresponding private key in the partner's protected signing service or operator workstation; use a dedicated auditor principal.

```bash
python3 deploy/field-evidence/build_pilot_episode_audit_index.py \
  --ledger /secure/governed/pilot/pilot-field-ledger.json \
  --audit-root /secure/governed/pilot/episode-audits \
  --output /secure/governed/pilot/pilot-episode-audit-index.json \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256
```

The index requires each manifest-linked completed observation to have exactly one passing local source audit with the same pilot, run, manifest ID and digest, and source digest, and verifies each report attestation against the configured principal and exact allowed-signers digest. Missing observations and completed observations without an episode manifest remain in the index as unresolved; they never count as a complete audit. A `PASS` means all sampled rows had a matching, signed local source audit, while `INCOMPLETE` preserves unresolved rows. This verifies configured-key possession and exact report content only; it does not authenticate the saved pilot receipt, auditor identity or role, source origin, physical outcome, consent/privacy/retention, or sampling frame.

Run the full receipt-to-audit check and save a small deterministic result report:

```bash
python3 deploy/field-evidence/verify_pilot_evidence_bundle.py \
  --receipt /secure/governed/pilot/pilot-report-receipt.json \
  --ledger /secure/governed/pilot/pilot-field-ledger.json \
  --index /secure/governed/pilot/pilot-episode-audit-index.json \
  --audit-root /secure/governed/pilot/episode-audits \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --report /secure/governed/pilot/pilot-bundle-verification.json
```

This recomputes the ledger from the exact receipt bytes, rebuilds the index from the ledger and current audit files, and requires the saved ledger and index to match byte-for-byte. It returns `PASS` only when every sampled opportunity has a local audit; a coherent bundle with missing outcomes or unlinked observations produces `INCOMPLETE` and exit code 2. Any digest, input, or audit mismatch fails verification. The report proves internal consistency only, not authenticity or field validity.

Optionally seal the exact receipt, derived ledger, audit index, and each matched audit-report digest with a partner-managed OpenSSH key. Keep the key and `allowed_signers` policy inside the partner's governed boundary. The signature records configured-key possession and exact-byte binding; it does not prove WorldOS authorship, reviewer qualification, source origin, physical outcomes, consent, privacy, retention, or representative sampling. An `INCOMPLETE` bundle may be signed and remains `INCOMPLETE` when verified.

```bash
python3 deploy/field-evidence/verify_pilot_evidence_bundle.py \
  --receipt /secure/governed/pilot/pilot-report-receipt.json \
  --ledger /secure/governed/pilot/pilot-field-ledger.json \
  --index /secure/governed/pilot/pilot-episode-audit-index.json \
  --audit-root /secure/governed/pilot/episode-audits \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --principal partner-evidence \
  --signing-key /secure/governed/keys/partner-ed25519 \
  --seal-manifest-out /secure/governed/pilot/pilot-bundle-seal.json \
  --signature-out /secure/governed/pilot/pilot-bundle-seal.json.sig

python3 deploy/field-evidence/verify_pilot_evidence_bundle.py \
  --receipt /secure/governed/pilot/pilot-report-receipt.json \
  --ledger /secure/governed/pilot/pilot-field-ledger.json \
  --index /secure/governed/pilot/pilot-episode-audit-index.json \
  --audit-root /secure/governed/pilot/episode-audits \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256 \
  --principal partner-evidence \
  --seal-manifest /secure/governed/pilot/pilot-bundle-seal.json \
  --signature /secure/governed/pilot/pilot-bundle-seal.json.sig \
  --allowed-signers /secure/governed/keys/allowed_signers
```

The verifier recomputes all internal derivatives and the canonical seal manifest before checking the signature under the exact configured principal and `worldos-pilot-evidence-bundle-v1` namespace. Preserve the verification report and governed signer/key policy references alongside the partner-held packet. A verified signature does not change the receipt's unverified status or enable WorldOS claims.

The picking board can also record an immutable terminal disposition for an assigned trial that will not receive a complete measurement: `FAILED`, `ABORTED`, `MISSING`, or `EXCLUDED`. A `FAILED` disposition requires a physical run reference and an episode manifest bound to that exact study, trial, policy revision, and setup. ABORTED, MISSING, and EXCLUDED dispositions require an operator, reason, and time; physical references may be supplied together when available. A recorded measurement is `COMPLETED` even when its physical outcome is a failure, because the measurement exists and records that outcome. A trial with neither observation nor disposition remains unaccounted.

After saving the latest study response and frozen assignments, export the status ledger without retyping trial IDs or statuses:

```bash
python3 deploy/field-evidence/export_picking_trial_ledger.py \
  --study-response /secure/governed/study/picking-study-response.json \
  --assignments /secure/governed/study/frozen-assignments.json \
  --ledger /secure/governed/study/trial-status-ledger.json
```

The exporter binds the ledger to the exact assignment bytes. It omits trials that still lack both an observation and an explicit disposition, so reconciliation continues to report an incomplete ledger instead of inferring why a trial is absent. The saved API response is unsigned and operator supplied; the exporter does not authenticate it or establish that a disposition is valid. Keep the response, ledger, and source evidence in the partner's governed boundary.

Create and later recheck a deterministic local reconciliation report:

```bash
python3 deploy/field-evidence/reconcile_trial_frame.py \
  --create /secure/governed/reports/trial-reconciliation.json \
  --frame /secure/governed/study/frozen-frame.json \
  --assignments /secure/governed/study/frozen-assignments.json \
  --ledger /secure/governed/study/trial-status-ledger.json

python3 deploy/field-evidence/reconcile_trial_frame.py \
  --verify /secure/governed/reports/trial-reconciliation.json \
  --frame /secure/governed/study/frozen-frame.json \
  --assignments /secure/governed/study/frozen-assignments.json \
  --ledger /secure/governed/study/trial-status-ledger.json
```

To bind every `COMPLETED` or `FAILED` trial to a local episode receipt audit, build the index from the exact ledger bytes and saved local audit reports. The builder discovers JSON reports under the audit root, derives trial and episode IDs from each report, sorts bindings, and records each report's exact byte digest. It rejects missing or duplicate evaluable-trial audits, audits for unknown trials, malformed JSON, symlinks, and output overwrites:

```bash
python3 deploy/field-evidence/build_trial_episode_audit_index.py \
  --ledger /secure/governed/study/trial-status-ledger.json \
  --audit-root /secure/governed/reports/episode-audits \
  --output /secure/governed/study/episode-audit-index.json \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256
```

Pass the generated index and the same trusted local audit-report root to the reconciler. Its report fails if an evaluable trial lacks exactly one passing audit, if an episode manifest is reused across trials, if the audit digest or episode ID differs, or if an audit file path traverses or follows a symlink:

```bash
python3 deploy/field-evidence/reconcile_trial_frame.py \
  --create /secure/governed/reports/trial-reconciliation-with-episodes.json \
  --frame /secure/governed/study/frozen-frame.json \
  --assignments /secure/governed/study/frozen-assignments.json \
  --ledger /secure/governed/study/trial-status-ledger.json \
  --episode-audit-index /secure/governed/study/episode-audit-index.json \
  --audit-root /secure/governed/reports \
  --auditor-allowed-signers /secure/governed/keys/episode-auditors \
  --auditor-principal partner-source-auditor \
  --auditor-allowed-signers-sha256 GOVERNED_EPISODE_AUDITOR_ALLOWLIST_SHA256
```

The linked audit must carry a study_ref equal to the frozen frame and a trial_ref equal to the assignment, retain `OPERATOR_SUPPLIED_UNVERIFIED`, `LOCALLY_RECOMPUTED_AND_SIGNATURE_VERIFIED_CONFIGURED_KEY`, and `receipt_signer_identity_verified=false`, and set `source_manifest_binding_verified=true` after matching the v2 receipt binding to the saved episode response. Trial and pilot index builders, trial reconciliation, and pilot-bundle verification also require a valid detached report attestation under the configured auditor principal and pinned allowlist digest. Missing, false, modified, or unsigned reports fail closed. The attestation proves configured-key possession and binds exact report content; it does not authenticate the WorldOS response, real signer identity or role, or physical source origin. Store the complete bundle and governed auditor policy in the partner's system; CI uses synthetic fixtures only.

The report distinguishes `TARGET_COUNT_MET`, `TARGET_COUNT_GAP`, and `INCOMPLETE_LEDGER`, includes per-stratum counts for every status, and refuses to overwrite an existing report. A failed trial counts as an evaluable outcome; an abort, missing record, exclusion, or unaccounted assignment remains visible and does not count toward the target. A count target is not a representative sample: this tool cannot judge the sampling frame, selection bias, consent, privacy, safety approval, outcome validity, or physical evidence authenticity. Keep inputs and reports in the partner's governed system. CI uses synthetic fixtures only.

## Entry conditions

The partner's authorized research, privacy, safety, and site owners must approve the protocol before collection. Record these in the partner's governed system:

- Exact decision question, target task family, policy revisions, hardware/setup, comparator, and deployment/site scope.
- Named site owners and operators, independent safety-stop authority, incident contact, approved maintenance window, and study oversight/consent determination for each site and jurisdiction.
- Inclusion/exclusion rules and a sampling frame that covers the intended deployment population, including relevant sites, tasks, shifts, operators, and environmental conditions. Explain known frame gaps and selection bias. A convenience sample cannot support broader population claims.
- Predeclared outcomes, failure taxonomy, safety interventions, missing-data rules, analysis plan, stopping rules, sample-size rationale, and any stratified or paired comparison. Freeze them before looking at outcomes.
- Approved media/data location, access boundary, encryption, data minimization, retention/deletion schedule, incident response, and a separate policy for sensitive footage. Consent, privacy approval, and retention enforcement must be verified by their responsible owners; an operator-entered reference is not proof.
- A plan for verifying source bytes and binding each episode to site, task, physical run, policy revision, setup, sampling frame, and timestamp. Record who computes and independently checks hashes.

If any approval, safety owner, defensible sampling frame, protected evidence store, or required source-verification method is absent, set the study to `NOT_RUN`. Do not substitute public replay, simulation, one-site data, or metadata-only manifests.

## Freeze and collect

1. Assign a study ID and freeze the protocol, decision thresholds, policy/checkpoint digests, setup, sampling frame, and analysis code/version. Store immutable copies and hashes in the partner's governed system.
2. Before each trial, verify the site/task stratum, operator authorization, consent state, safety controls, incumbent/candidate identity, setup calibration, and recording path. Stop if the independent safety authority or any required control is unavailable.
3. Randomize or counterbalance candidate/comparator order when appropriate to the study design. Capture predictions and expected outcomes before revealing physical outcomes. Preserve all assigned trials, including failures, aborts, missing outcomes, and operator interventions; do not silently drop inconvenient records.
4. Store raw evidence only in the approved partner-controlled location. Verify each source object's bytes, compute SHA-256 from the stored bytes, and retain the immutable object version, access/consent reference, verifier identity, and verification time. Never infer byte verification from an operator-entered hash.
5. Create a metadata-only WorldOS episode manifest using opaque references, then bind its ID to the matching paired-trial or pilot observation. The WorldOS manifest reports source hash, consent, privacy, and retention as unverified; keep that status until the owning systems provide separate evidence.
6. At each site, reconcile assigned, completed, aborted, failed, missing, and excluded trials against the frozen frame. Explain every deviation and intervention. Verify that no candidate or outcome was relabeled after collection.

## Analyze and decide

Analyze the frozen primary outcome and failure rules exactly as preregistered. Report the denominator, missingness, exclusions, uncertainty, site/task/shift strata, and all safety interventions. Keep site-specific results visible; pooling must not hide a failing stratum or frame coverage gap. Separate measured outcomes from operator reports, model predictions, replay, and simulation.

An evidence result applies only to the recorded revisions, hardware, setup, sites, strata, protocol, and time window. Generalization beyond them requires a justified frame and analysis. A successful finite trial does not establish fleet-wide safety or a population success rate without adequate representative coverage. A WorldOS manifest or receipt does not certify consent, privacy, source bytes, retention, or study approval.

## Acceptance record

Store this record and references to raw protected evidence in the partner's governed system. Do not put credentials, personal data, or media locations in WorldOS manifests or source control. `PASS` requires the frozen criterion and evidence for every required field; `NOT_RUN`, missing, and inconclusive remain non-passing.

| Field | Initial state |
| --- | --- |
| Study ID, protocol version/hash, decision question, and UTC window | `NOT_RUN` |
| Study oversight, consent, privacy, safety, and site approval references | `NOT_RUN` |
| Sites, task strata, hardware/setup, policy/checkpoint digests | `NOT_RUN` |
| Sampling frame, inclusion/exclusion rules, known coverage gaps | `NOT_RUN` |
| Frozen outcomes, failure rules, sample-size rationale, and analysis version | `NOT_RUN` |
| Trial assignment, prediction-before-outcome records, and comparator order | `NOT_RUN` |
| Episode manifest IDs and matching physical run/site/task/revision bindings | `NOT_RUN` |
| Source-byte verification receipts, immutable object versions, and verifier | `NOT_RUN` |
| Consent/privacy/retention enforcement evidence from owning systems | `NOT_RUN` |
| Counts for assigned, completed, failed, aborted, missing, and excluded trials | `NOT_RUN` |
| Per-site/stratum outcomes, uncertainty, safety interventions, and deviations | `NOT_RUN` |
| Independent reviewer, bounded conclusion, and follow-up owner | `NOT_RUN` |

No physical field evidence is established by this protocol or its empty template. Claims remain `draft_awaiting_meaning_review` with `claims_allowed=false` until qualified human Meaning Review is completed in the governed source. Never describe synthetic, public replay, single-host, one-site, or otherwise unrepresentative evidence as multi-site field validation.
