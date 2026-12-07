# Production database backup and restore acceptance

This procedure is for a deployment owner to prove that the WorldOS PostgreSQL state can be recovered on the intended topology. It is an acceptance plan, not evidence that backups, encryption, retention, or a production restore are configured. The base repository helper creates an unencrypted `pg_dump` custom archive and unsigned SHA-256 sidecar. The protected-bundle wrapper can encrypt that archive for a deployment recipient, but neither tool copies data off host or enforces retention.

## Prepare an encrypted backup bundle

The repository can package the custom dump and its checksum sidecar into an `age`-encrypted archive. Create and validate the dump using the existing helper, then encrypt to the approved public recipient:

```bash
cd platform/backend
python -m app.postgres_backup backup \
  --database-url-env WORLDOS_DATABASE_URL \
  --destination /secure/backup-staging/worldos.dump
cd ../..
python3 deploy/database/protected_backup.py encrypt \
  --backup /secure/backup-staging/worldos.dump \
  --destination /secure/backup-staging/worldos.dump.tar.age \
  --recipient "$WORLDOS_AGE_RECIPIENT"
python3 deploy/database/protected_backup.py verify \
  --encrypted /secure/backup-staging/worldos.dump.tar.age \
  --identity-file /secure/backup-keys/recovery-identity.txt
```

Set `WORLDOS_AGE_RECIPIENT` to the approved public recipient; it is not a secret. The encrypted output refuses replacement and is created with mode `0600`. The private age identity must be a regular non-symlink file with mode `0600` or stricter. Verification decrypts into a private temporary directory, rejects unsafe or unexpected archive members, and checks the dump against its checksum before cleaning up. Restore can decrypt and pass the verified dump to the existing empty-target, single-transaction restore path:

```bash
# Ensure WORLDOS_RESTORE_URL is supplied by the approved secret manager.
python3 deploy/database/protected_backup.py restore \
  --encrypted /secure/backup-staging/worldos.dump.tar.age \
  --identity-file /secure/backup-keys/recovery-identity.txt \
  --manifest /secure/backup-staging/worldos.dump.tar.age.manifest.json \
  --signature /secure/backup-staging/worldos.dump.tar.age.manifest.json.sig \
  --allowed-signers /secure/backup-keys/allowed_signers \
  --principal worldos-production-backup \
  --target-url-env WORLDOS_RESTORE_URL
```

Age encryption protects confidentiality and authenticates ciphertext integrity to recipients. It does not prove who produced the backup. When an origin-signature policy is configured, the restore command verifies the supplied signature policy before decrypting or restoring. Copy, off-host storage, immutable object versions, retention/lock policy, key custody, RPO/RTO measurement, and independent review remain deployment-owned. Do not mark the recovery record `PASS` from these local commands alone.

### Authenticate the backup signer

For deployments that require producer authentication, sign the ciphertext-bound manifest with a separately governed OpenSSH signing key. The public key must appear in an `allowed_signers` file under the exact principal configured for the backup role:

```bash
python3 deploy/database/protected_backup.py sign \
  --encrypted /secure/backup-staging/worldos.dump.tar.age \
  --manifest /secure/backup-staging/worldos.dump.tar.age.manifest.json \
  --signature /secure/backup-staging/worldos.dump.tar.age.manifest.json.sig \
  --signing-key /secure/backup-keys/backup-signing-key \
  --principal worldos-production-backup

python3 deploy/database/protected_backup.py verify-signature \
  --encrypted /secure/backup-staging/worldos.dump.tar.age \
  --manifest /secure/backup-staging/worldos.dump.tar.age.manifest.json \
  --signature /secure/backup-staging/worldos.dump.tar.age.manifest.json.sig \
  --allowed-signers /secure/backup-keys/allowed_signers \
  --principal worldos-production-backup
```

The signed manifest binds the exact encrypted file's SHA-256 and size to the named principal. Signature verification must pass before decryption or restore. The restore command enforces this when all four signature-policy options are supplied together. Keep the signing private key in a deployment secret manager or hardware-backed service; the repository does not provision, rotate, or attest that key or principal. The disposable CI test generates its own temporary key and allowed-signers file, so it demonstrates signature interoperability only.

## Entry conditions

Record these before the drill:

- Named service owner, recovery operator, independent reviewer, and maintenance window.
- The protected source instance and exact backup point, with UTC timestamps and source deployment/version identifiers.
- The deployment-managed backup mechanism, encryption key reference, off-host location, access policy, retention period, and immutable/versioning policy. Do not include credentials, key material, customer data, or raw connection URLs in the evidence record.
- Predeclared recovery point objective (RPO), recovery time objective (RTO), acceptable data-loss window, and the application-level checks that must pass before service returns.
- A separate empty restore target on the intended recovery topology, with its own secret-managed connection string. Never point the restore command at production or at the source database.
- An approved method to inspect row counts and run application smoke checks without exporting production rows to the drill record.

If the owner, protected backup, key access, empty target, retention policy, or RPO/RTO is missing, mark the drill `NOT_RUN`; do not treat the CI PostgreSQL service or a local backup file as production recovery evidence.

## Run the drill

1. Capture the backup point and confirm its encryption, off-host copy, object version, retention lock, and access controls using the approved provider console or tooling. Store only opaque object/version references in the record.
2. Retrieve a drill copy through the deployment's normal recovery path. Verify it remains protected in transit and at rest. If using the repository helper for a dump, use a fresh empty work directory and deployment secret variables:

   ```bash
   cd platform/backend
   python -m app.postgres_backup backup \
     --database-url-env WORLDOS_DATABASE_URL \
     --destination /secure-drill-dir/worldos.dump
   python -m app.postgres_backup inspect \
     --backup /secure-drill-dir/worldos.dump
   ```

   This helper writes the dump and an unsigned `.sha256` sidecar without replacing existing files. The sidecar detects accidental byte changes only when kept with a trusted copy; it is not a signature, encryption, or proof of origin. Protect the dump with deployment-managed encryption and access controls before copying it off host.
3. Provision a new empty database on the declared recovery topology. Set its URL through the secret manager as `WORLDOS_RESTORE_URL`; do not place the URL on the command line or in the record. Restore the drill copy:

   ```bash
   python -m app.postgres_backup restore \
     --backup /secure-drill-dir/worldos.dump \
     --target-url-env WORLDOS_RESTORE_URL
   ```

   The helper verifies the archive and checksum, refuses a target with user objects, and uses `pg_restore --single-transaction`. It does not create the database, remove objects, encrypt data, validate ownership policy, or prove the provider's off-host backup path.
4. Run the predeclared database and application checks against the restored target. Compare expected schema and privacy-safe counts, exercise representative read/write paths, and verify that auth, review status, evidence chains, and required artifacts load. Do not make control-plane writes to production during this drill.
5. Measure RPO from the newest accepted source commit/event present after restore and RTO from declared recovery start through passing application checks. Record missing data, manual steps, failed checks, alerts, and any rollback or cleanup. Keep the target isolated until the reviewer accepts the result; dispose of drill copies under the approved retention policy.

## Acceptance record

Store the completed record in the deployment's governed evidence system and link raw provider evidence there. `PASS` requires the predeclared criterion and its evidence. `NOT_RUN`, absent telemetry, or an inconclusive check does not pass.

| Field | Initial state |
| --- | --- |
| Drill ID, UTC window, and maintenance approval | `NOT_RUN` |
| Source deployment/version and backup point reference | `NOT_RUN` |
| Backup mechanism, encryption key reference, object version, and retention proof | `NOT_RUN` |
| Off-host access policy and recovery path reference | `NOT_RUN` |
| Restore target deployment, region/topology, and empty-target proof | `NOT_RUN` |
| Predeclared RPO, RTO, and accepted data-loss window | `NOT_RUN` |
| Archive verification and trusted checksum/signature evidence | `NOT_RUN` |
| Schema, privacy-safe counts, application smoke, auth, and chain checks | `NOT_RUN` |
| Measured RPO/RTO and deviations | `NOT_RUN` |
| Operator, independent reviewer, decision, and follow-up owner | `NOT_RUN` |
| Drill-copy cleanup and retention evidence | `NOT_RUN` |

A successful drill covers only the recorded backup point, topology, checks, and time window. It does not prove multi-site physical recovery, field safety, representative outcomes, or claim approval. Vision and research claims must remain `draft_awaiting_meaning_review` with `claims_allowed=false` until a qualified human completes Meaning Review in the governed source.

## Machine-check the recovery packet

Copy [`recovery-record.template.json`](recovery-record.template.json) into the deployment's governed evidence workspace. Fill in the frozen source/target references, predeclared RPO/RTO, check statuses, and evidence entries. Each evidence entry names a file relative to a separately protected staging root and the expected lowercase SHA-256 of its exact bytes. Use privacy-reviewed, minimized artifacts; do not stage database dumps, credentials, key material, raw customer records, or unrestricted provider exports. The verifier caps individual evidence files at 20 MiB and all staged evidence at 100 MiB.

```bash
python3 deploy/database/verify_recovery_record.py \
  /secure/recovery-evidence/recovery-record.json \
  --evidence-root /secure/recovery-evidence/staged
```

The verifier rejects duplicate or unknown fields, missing evidence for `PASS` checks, digest mismatches, symlinks and path traversal, RPO/RTO misses, inconsistent decision states, and a reviewer principal equal to the operator principal. It reads each evidence file through a no-follow file descriptor, checks the same bounded byte snapshot that it hashes and parses, and rejects a file changed during the read. A `PASS` requires all eight checks, scoped source/backup/target references, measurements within the frozen limits, and a timestamped reviewer assertion. The report explicitly says deployment facts and reviewer qualification are unauthenticated; the record is not a production recovery result until its linked evidence and identities are independently accepted.

For `offhost_retention: PASS`, include at least two evidence files in this order: a normalized receipt based on [`offhost-retention-receipt.template.json`](offhost-retention-receipt.template.json), then the exact raw provider capture(s) that support it. The verifier checks that the receipt names the same encrypted object reference and SHA-256 as the recovery scope, has a version ID, declares encryption and versioning, uses a retention lock mode, and retains the object for at least its declared minimum period. Record an opaque access-policy reference. Keep raw captures privacy reviewed and within the evidence size limits. The normalized receipt and its raw captures remain operator-supplied declarations: this verifier does not authenticate a provider, query remote storage, or prove the capture is complete. Until a qualified independent reviewer accepts those exact artifacts, external off-host retention remains `UNKNOWN`.

Optionally sign the exact validated record bytes with a separately governed OpenSSH key, and verify the packet against the recovery-reviewer principal in an `allowed_signers` file:

```bash
python3 deploy/database/verify_recovery_record.py \
  /secure/recovery-evidence/recovery-record.json \
  --evidence-root /secure/recovery-evidence/staged \
  --signing-key /secure/recovery-keys/recovery-review-key \
  --signature-out /secure/recovery-evidence/recovery-record.json.sig \
  --principal recovery-reviewer

python3 deploy/database/verify_recovery_record.py \
  /secure/recovery-evidence/recovery-record.json \
  --evidence-root /secure/recovery-evidence/staged \
  --signature /secure/recovery-evidence/recovery-record.json.sig \
  --allowed-signers /secure/recovery-keys/allowed_signers \
  --principal recovery-reviewer
```

The signature covers the exact JSON bytes, including whitespace, and therefore its declared evidence digests. The verifier checks the exact packet bytes before accepting the signature. A valid signature proves possession of the configured private key under the supplied allowlist; it does not prove the named person's identity, reviewer qualification, or independence. The report always leaves `assertions_authenticated` false.

## Package an offline recovery review bundle

After the record and its staged artifacts have been checked, package the exact record bytes and every referenced evidence file for an offline reviewer. A `PASS` record must include the detached review signature, allowlist, a caller-supplied SHA-256 pin for that allowlist, and the same principal declared as the independent reviewer:

```bash
python3 deploy/database/recovery_record_bundle.py create \
  --record /secure/recovery-evidence/recovery-record.json \
  --evidence-root /secure/recovery-evidence/staged \
  --signature /secure/recovery-evidence/recovery-record.json.sig \
  --allowed-signers /secure/recovery-keys/allowed_signers \
  --allowed-signers-sha256 REVIEWER_POLICY_SHA256 \
  --principal recovery-reviewer \
  --output /secure/recovery-evidence/recovery-review-bundle.zip

python3 deploy/database/recovery_record_bundle.py verify \
  --bundle /secure/recovery-evidence/recovery-review-bundle.zip \
  --allowed-signers-sha256 REVIEWER_POLICY_SHA256 \
  --principal recovery-reviewer
```

Verification checks the fixed ZIP inventory, exact record digest, every staged evidence digest, recovery thresholds, and the detached signature. It performs no database restore or provider query. The bundle does not contain the encrypted database backup itself; keep that object under its separately governed encrypted retention policy. The ZIP is not encrypted and may contain provider or deployment metadata, so keep it in protected storage and encrypt it before transfer when required. Successful replay establishes internal byte consistency and configured-key possession only; deployment facts, provider truth, human identity, reviewer qualification, and actual off-host custody remain external.
