# WorldOS — Overall North Star Review and Pursuit Plan

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

## 1. The practical question

For the current milestone-by-milestone status and remaining external dependencies, see [North Star execution status](NORTH-STAR-EXECUTION-STATUS.md). This status ledger does not change the evidence limits below.

When should a robotics team let a particular policy revision perform a particular physical job, and what is the smallest physical experiment that could change that decision?

WorldOS should be the evidence and decision system around that choice. It should bind a frozen job, policy revisions, setup, pre-outcome predictions, physical observations, failure rules, and the resulting decision into a replayable record. It should show where that record stops supporting a conclusion. The system should choose a next experiment only when the experiment can resolve a predeclared uncertainty or decision.

This is the most coherent center of gravity in the repository. Simulation, world-action models, executable rules, TruthBench, the kernel, acquisition, passports, and fleet monitoring are useful insofar as they strengthen this decision loop. They are not separate product promises.

## 2. What the repository already establishes

The repository has moved through a clear sequence:

1. **WorldOS v1 — compare predictions with physical outcomes.** Products A–D provide counterfactual simulation, action runtime, executable transition rules, and multi-axis evaluation. The picking and pilot workflows make matched physical evidence and sampling limitations visible.
2. **WorldOS v2 — diagnose and acquire.** Residual audits distinguish perception, dynamics, and horizon faults; acquisition prioritizes site/task strata; lineage checks guard train/validation splits; passports bind technical and physical gates.
3. **WorldOS v3 — chain the evidence.** A kernel cycle persists stage artifacts and verifies a SHA-256 chain before technical release.
4. **WorldOS v4 — govern deployment.** Progressive rollout monitors site telemetry, rolls back on explicit thresholds, and emits an acquisition plan for the failing stratum.
5. **WorldOS v5 — recovery, worker routing, and review controls landed.** The repository now has a deterministic recovery path, a fail-closed worker protocol, route receipts, and an append-only Meaning Review workflow. These are implementation milestones; independent worker operation, production identity, qualified human review, and representative physical evidence remain open.

The durable product asset is not a model leaderboard. It is a trustworthy history connecting a prediction to a physical outcome and the decision that followed.

## 3. Strategic thesis

WorldOS earns trust by making four boundaries explicit:

- **Prediction versus observation:** A simulated or imagined result never becomes a physical outcome by presentation alone.
- **Technical validity versus human meaning:** Hashes and tests establish integrity and gate results; a human decides whether a written claim means what it says.
- **Finite evidence versus field generalization:** A bounded job certificate does not establish a population rate without a defensible sampling frame.
- **Availability versus permission to act:** A healthy worker or a completed kernel cycle does not independently authorize robot actuation.

Every interface should make these distinctions easy to inspect and hard to erase.

## 4. The product loop to pursue

```mermaid
flowchart LR
  A[Freeze job, setup, revisions, and failure rule] --> B[Predict before outcome]
  B --> C[Select smallest decision-changing physical test]
  C --> D[Collect matched, identified physical outcomes]
  D --> E[Check lineage, support, and invariants]
  E --> F[Issue bounded decision receipt]
  F --> G[Monitor approved site and task strata]
  G -->|drift or regression| H[Rollback and preserve incumbent]
  H --> I[Collect fresh pairs for failing stratum]
  I --> E
```

The loop must remain useful when GPU models, partner data, or site sampling frames are absent. In those cases, deterministic kernels can exercise the control flow, while the interface says exactly which real-world evidence is missing.

## 5. How each current product serves the thesis

| Capability | Job in the decision loop | Evidence boundary to preserve |
|---|---|---|
| Picking / paired promotion | Freeze the comparison, failure rule, and finite decision | Unfinished pairs must remain unresolved; finite job results are not field rates |
| Pilot / field support | Measure decision cost and separately sampled outcomes | Partner frame quality controls generalization; missing timing stays unknown |
| Product A simulation | Generate counterfactuals and choose informative follow-up tests | Simulated outcomes are not physical validation |
| Product B runtime / shield | Enforce action latency and invariant safety bounds | A shield pass does not prove task success or deployment coverage |
| Product C sandbox | Make executable assumptions and counterexamples inspectable | A code model covers only the rules it represents |
| Product D TruthBench | Detect control, conservation, geometry, and utility failures | Visual proxies or one aggregate score cannot certify a release |
| Residuals / acquisition | Attribute observed mismatch and prioritize new physical evidence | Priority is a collection heuristic, not an expected field improvement claim |
| Kernel / passport | Bind persisted checks into a verifiable technical gate | Chain integrity is not a human meaning approval or a population claim |
| Fleet | Monitor, roll back, and bound approved deployment | Success at one observed site does not transfer automatically to another |
| Worker mesh | Select an available compatible implementation for a declared task | Routing estimates and worker health do not establish certification |
| Meaning Review | Record a human decision about the interpretation and wording | Editorial acceptance cannot alter technical artifacts or issue a passport |

## 6. Recommended WorldOS v5 scope

### 6.1 Complete recovery after rollback

Treat `HALTED_ROLLBACK` as a durable state with a specific failing site/task stratum. Accept only fresh, persisted observations and manifests recorded after the verified rollback, bind source hashes to those manifest artifacts, require candidate-revision evidence, verify disjoint train/validation lineage, enforce a proportional step budget, run a fresh kernel cycle, and verify every linked artifact. Resume only against the exact failed site after a valid chain and an `ISSUED` passport clear the required gates. Keep the incumbent active until this transition completes. A metadata manifest still does not verify source bytes, consent, privacy, retention, or population representativeness.

The recovery regression tampers with the persisted result of a sealed physical release certificate and verifies that resume fails with HTTP 409 while the deployment remains `HALTED_ROLLBACK` and the site remains `ROLLED_BACK`. Full local acceptance and hosted CI run `47362375580` on `1527746a625865e26cb38782d91443bfe4d413db` passed. This is repository integrity coverage; it does not establish authenticity of the operator or underlying physical source.

Do not let a caller pass booleans such as `lineage_passed`, `chain_valid`, or `passport_issued` as proof. Recompute those values from persisted artifacts at resume time. Preserve all earlier rollback events and link the recovery cycle and new receipt into the event history.

### 6.2 Evolve the existing adapter boundary into a worker mesh

The platform already documents operator-managed HTTP workers in `platform/README.md`, and the API has a standalone HTTPAdapter worker. Build on that protocol instead of creating a second, incompatible registry. Add persisted worker identity, heartbeat freshness, revision pinning, hardware and operation declarations, queue depth, timeouts, and circuit-breaker state. Treat endpoint registration as an egress boundary: allow loopback for development, require an exact operator host allowlist for remote workers, and reject embedded credentials and URL suffix tricks. This application-layer guard does not replace production network egress rules, worker authentication, or TLS identity checks.

`platform/backend/scripts/verify_worker_mesh_docker.sh` tests the gateway against two authenticated worker-protocol containers on an isolated Docker network. It verifies primary-to-backup failover, total worker loss returning HTTP 502 with a persisted receipt for both failed attempts, a corresponding increment in `failed_route_count` while certified-decision cost remains `UNKNOWN`, reconnection, and primary recovery after restart. The `/api/v1/metrics` endpoint exposes bounded worker outcome and attempt counters, so successful HTTP 200 fallback routes remain observable; starter alerts cover failed routes, fallbacks, and process-capacity rejection. Worker outcomes and attempts now update atomically in database-backed aggregate counters, with no worker, route, adapter, or payload labels. They survive API process restarts while the application database is retained; `worldos_worker_route_metrics_storage_available` indicates whether the scrape read those durable counters. A database recreation or rewind resets them, and Prometheus still needs external time-series retention. HTTP request counters remain process-local. `promtool test rules` now checks positive and negative counter examples for each worker alert; local validation passed; hosted CI run `47361148356` passed platform acceptance, PostgreSQL integration, and labs/governance/source-pin/Prometheus checks on `0e85891f4ec382a7fc470b9bbf08ad132e05acdd`. The previous metrics implementation passed hosted CI run `47358993483` on `97582aa10912832fa33c5b59608b58f670a7440d`. The fixtures share one Docker host and do not model separate operators, production TLS identity, external network boundaries, or a physical fleet.


The worker outcome and attempt counters now use atomic upserts in a dedicated database table. Route receipt writes and their counters share a transaction; over-capacity and no-candidate observations use short transactions. A storage-availability gauge makes failed counter reads explicit, and `WorldOSWorkerRouteMetricsStorageUnavailable` tickets if the gauge remains zero for two minutes; positive and negative Prometheus rule tests cover the condition. Failed standalone counter writes are buffered, keep the gauge unhealthy, and are flushed transactionally on a later successful write or scrape; a regression checks both recovery and no double counting. Buffered observations remain process-local and can be lost if the process stops before a successful flush. The local backend suite passes 273 tests with 8 skipped, including a counter read from a fresh metrics registry after a simulated process restart. A 16-writer PostgreSQL regression is included in the hosted integration gate; hosted run `47510327126` passed platform, PostgreSQL, and governance/source-pin gates on exact commit `5aa5dd8d9a96a19f04433ab1e67d775adf0380fd`. Database recreation or rewind resets aggregate counters, and external time-series retention remains deployment-owned.
Keep hard real-time action selection local to the site and fail closed if its safety path is unavailable. HTTP workers expose only `probe` and `rollout`; their request schema rejects direct `action` calls before adapter invocation, even though the local Cosmo adapter retains action inference. Route noncritical rollout, probe, or audit tasks by compatible hardware, worker-reported latency filters, and declared cost. Treat those reported values as candidate-selection hints, not measured service-level guarantees; preserve gateway-observed durations separately in route receipts. Exclude candidates with unknown latency when an explicit latency filter is requested. Any fallback must preserve the request's revision, operation, hardware, latency, and cost constraints; when none qualifies, fail closed. Distinguish a no-candidate response from a persisted record that all attempted workers failed, and make the selected worker and every fallback visible in the receipt. A deterministic local adapter must always exercise the same routing contract in CI.

Bound worker-gateway ingress and egress before parsing: reject oversized streamed client requests and remote worker responses, apply a per-operation transport timeout and monotonic total response deadline, validate worker JSON envelopes with bounded nesting, and cover each bound with route tests. Retry once on another compatible remote worker after a transport or response failure, recording each attempt. Snapshot route candidates in a short transaction, release database resources during inference, and use separate short transactions for breaker updates and receipt persistence. Serialize breaker read-modify-write operations with row locks so concurrent failures are not lost. Cap concurrent worker routes per process; report saturation as retryable overload and measure aggregate capacity on the deployed worker count.

Apply a default 16 MiB streaming cap to API mutation request bodies before parsing, with a stricter 1 MiB cap for standalone passport issuance because caller-provided setup parameters enter the canonical artifact. Read routes are not subject to the mutation cap. These limits protect the application parser and hashing path, not upstream proxies or deployment infrastructure.

Keep liveness and readiness distinct. `GET /api/v1/health` checks service/database reachability; `GET /api/v1/ready` fails closed when the application database or production write-auth configuration is unavailable, and now requires PostgreSQL in production so a local SQLite file cannot satisfy the release readiness probe. It still does not check workers, devices, partner evidence, billing, or physical safety. Deployment monitoring must verify those external components through their own governed probes.

Record the declared estimate for each route attempt and sum the attempted worker estimates for a route; return `UNKNOWN` if any attempt lacks a cost estimate. This is not billed-cost accounting. Define the certified-decision cost metric carefully: state whether one “decision” means one candidate/site decision or one completed certified study, count only issued receipts in the denominator, and identify the billing inputs. Return `UNKNOWN` when cost or denominator is unavailable. Do not imply an estimated edge cost is an observed saving.

### 6.3 Add a human Meaning Review ledger

Store append-only receipts with target type and content hash, reviewer identity, `Accept` / `Revise` / `Reject`, rationale, time, and previous receipt hash. The receipt must bind the exact text seen by the reviewer. A changed document requires a new hash and a new decision. Research ledger status and passport technical status remain separate fields.

`papers/findings-ledger.json` is the canonical governed source for research claim status in this repository; the catalog points to it, and CI now checks its status together with every vision document while rejecting duplicate JSON keys. Keep each at `draft_awaiting_meaning_review` and `claims_allowed: false` until a qualified human records Meaning Review in the governed source. Production reviewer tokens must be unique per identity and must not reuse the general API token, but these checks establish credential separation only. An API decision receipt must not silently edit the ledger, change a release gate, or turn an unrepresentative archive into a population claim.

Production Meaning Review now requires SHA-256-pinned references to the qualification policy, eligibility evidence, and conflict check, plus an explicit `clear` conflict status. The API places these values in the append-only hash chain, and the cockpit shows them on the review form and receipt table. It labels supplied eligibility and clear-conflict evidence `OPERATOR_SUPPLIED_UNVERIFIED`; it does not fetch the records or establish reviewer identity, qualification, independence, or authority. Static reviewer tokens still prove credential possession only. The [Meaning Review deployment procedure](../deploy/reviews/README.md) describes the operator handoff; identity-provider role verification and qualification remain deployment-owned. These receipt fields do not alter source status, release gates, technical certification, or field-claim support.

### 6.4 Add an optional, honest GPU bridge

Keep the deterministic adapter as the default. The optional `gpu` and `gpu-dino` extras now load exported WAM/VAE checkpoints lazily through an explicit inference endpoint, pin the loaded model revision, report the device, and reject unsupported checkpoint layouts. One public DINO-conditioned checkpoint has passed CPU execution-parity checks against the vendored upstream path on blank and varied deterministic synthetic inputs. Manual hosted run `47345541399` downloaded the pinned weight files, verified their hashes, and passed parity. The updated manual run `47349737766` also downloaded and verified the pinned model card and both checkpoints, then passed CPU reference parity; all standard hosted jobs passed too. This verifies these source bytes and execution compatibility for this pinned source only. It does not demonstrate task performance, safe control, or physical field validation. The gate keeps model weights and GPU availability out of default CI prerequisites. The model card describes one task and one scene, reports about 50% success in user-run attempts, and states all 91 task demonstrations were used for training. That is not representative validation. The [pinned checkpoint validation and source hashes](NORTH-STAR-V5-FEDERATED-WORLDOS.md#checkpoint-execution-validation) record this scope. Every deployment checkpoint must be independently pinned and reviewed before any resulting actions can enter a physical release decision. Never return calibrated synthetic outputs with a “GPU” label.

### 6.5 Make release acceptance records machine-checkable

The [production release procedure](../deploy/releases/README.md) has a version 5 JSON record template and a standard-library validator. A `PASS` requires all checks to carry governed references and SHA-256 digests; site, task, hardware, and revision scope; a source commit, immutable image digest, and UTC window; and successful required hosted CI jobs on that same commit. It also requires a signed-provenance attestation and SBOM digest cross-bound to the source repository, workflow, source commit, and image digest. The `validate_record.py` CLI performs the live CI check itself: it calls `verify_ci.py` for the exact repository, run ID, and source commit, requires each of the three required jobs to succeed, writes a deterministic report, and compares its digest to `checks.exact_commit_ci.evidence`. It also requires the exact runtime report bytes, recomputes their SHA-256, and cross-checks container ID, image config ID, immutable image reference/digest, source commit, and declared verification scope against the release record. PASS cannot use the CLI without `--ci-report-out`, `--runtime-report`, `--sbom`, `--provenance-report-out`, `--provenance-response-out`, and `--sbom-response-out`; offline Python validation is structural only. The CLI also compares `build_provenance.attestation_sha256` to the exact verified provenance response envelope, preserves both verified cosign response envelopes, and requires each raw envelope plus the deterministic signed-provenance report to be SHA-256 pinned in the check evidence (the provenance envelope also matches `build_provenance.attestation_sha256`). All three output paths must be new files. The verifier requires a completed `push` or `workflow_dispatch` run on `main` whose head repository matches the requested repository, rejecting pull requests and fork-origin runs. Tests reject workflow, branch, event, repository, commit, status, job, runtime report byte, and binding mismatches. On 2026-12-05, the live verifier accepted main run `47469945054` for source commit `00ec642d3e094a4fa543be74cec0cf4780c72e1c`; its deterministic JSON report and SHA-256 pin are archived in [`deploy/releases/ci-evidence/`](../deploy/releases/ci-evidence/). This proves the verifier path against one real main run, not release readiness. CI builds and smoke-tests a non-root candidate API image against PostgreSQL; the image uses a digest-pinned Python base and a universal SHA-256-pinned runtime dependency lock. The PostgreSQL job scans that CI-local image with pinned Syft and stores its CycloneDX SBOM with a receipt that cross-checks the SBOM digest, Docker image ID, and source revision label. This is reviewable CI evidence only. The workflow now also provides an opt-in, main-only GHCR publication path that waits for all required acceptance jobs, signs SLSA provenance and a reconciled CycloneDX SBOM with GitHub Actions OIDC, and verifies their exact bindings. It defaults off; hosted run `47507917760` passed the standard gates but correctly skipped publication. The new [`verify_build_provenance.py`](../deploy/releases/verify_build_provenance.py) verifies signed SLSA provenance and CycloneDX attestations against one immutable digest and exact source/workflow/run/SBOM fields. The new [`verify_running_image.py`](../deploy/releases/verify_running_image.py) checks that a healthy Docker container uses the same immutable registry digest and source revision label. Schema-v5 records and the release CLI require a pinned runtime report that matches the build reference and commit. Its tests use synthetic Docker responses; this milestone did not dispatch publication and no running production deployment was supplied, so live provenance and runtime identity remain `NOT_RUN`. This check is a local operator snapshot, not authenticated remote telemetry. GitHub API failures and missing deployment evidence must leave their checks `NOT_RUN`. The template stays `NOT_RUN` until an operator records governed evidence and an independent reviewer decides the release.

The companion [`pin_evidence.py`](../deploy/releases/pin_evidence.py) helper computes a file digest in bounded chunks and emits only a governed reference and SHA-256 value. [`verify_evidence.py`](../deploy/releases/verify_evidence.py) recomputes that digest against a preserved local file and rejects changed bytes. [`python_lock_sbom.py`](../deploy/releases/python_lock_sbom.py) generates a deterministic inventory of the production Python lock. [`reconcile_image_dependencies.py`](../deploy/releases/reconcile_image_dependencies.py) compares all discovered Python distributions in the CI image SBOM with the applicable Linux CPython lock entries, and the workflow retains its report with the SBOM and binding. It covers Python distributions only. [`bind_image_sbom.py`](../deploy/releases/bind_image_sbom.py) binds a Syft inventory of the CI-built image to that image's local ID and source revision, and the workflow retains both as artifacts. These review aids do not themselves sign or publish the image and do not prove deployed bytes; production release PASS still depends on a trusted signed attestation and separately verified deployed digest.

### 6.6 Verify partner-held source bytes without uploading them

The [field-evidence protocol](../deploy/field-evidence/README.md) includes `verify_source_files.py`, a local read-only helper that compares each file beneath a selected root with a metadata-only manifest. It rejects duplicate or ambiguous JSON, path traversal, and symlinks; the deterministic receipt records opaque references, byte counts, and SHA-256 values without paths or contents. CI exercises only synthetic regression fixtures and does not access partner evidence. The WorldOS API continues to label an operator-supplied hash `OPERATOR_SUPPLIED_UNVERIFIED`; this receipt does not authenticate the source, immutable object version, consent, privacy, retention, site, or sampling frame. A partner still must keep the receipt, object version, verifier identity, and verification time in its governed system. No physical field evidence is established by the tool or its tests.

### 6.7 Bind external byte-verification receipts to episodes without upgrading trust

The episode intake form accepts a partner-governed receipt reference, the receipt file's SHA-256, and the source SHA-256 claimed by that receipt. The API requires the three fields together and checks that the claimed source digest matches the episode's operator-supplied digest. It records the link as `REFERENCE_RECORDED_UNVERIFIED`, reports receipt contents as `NOT_FETCHED`, and propagates the same metadata to a matched picking or pilot observation. The saved manifest integrity digest covers both the receipt link and these statuses. This is an audit pointer, not verification: the API does not retrieve or authenticate receipt bytes, and `source_hash_status` remains `OPERATOR_SUPPLIED_UNVERIFIED`. No field validation, consent, privacy, retention, or representativeness claim follows from the link.

### 6.8 Audit a linked receipt and source bytes locally

The field-evidence protocol now includes `audit_episode_receipt_link.py`. It takes a saved metadata-only episode response, a partner-held receipt, the receipt's source manifest, and the source evidence root. It verifies the receipt file digest against the episode link, checks that the API fields remain explicitly unverified and not fetched, recomputes the receipt from the manifest and current bytes, and requires exactly one source with the episode's digest. The deterministic audit report contains no local paths or source contents. Seven focused regressions pass locally, and hosted run `47442720188` passed all required CI jobs on `15cd44767b09ab6762c7703afbc3728e86571067`; CI used synthetic fixtures only. This is a local consistency check over caller-supplied files: it cannot authenticate the API response or unsigned receipt, establish receipt authorship or a governed reference, or prove origin, consent, privacy, retention, or representative sampling. CI uses synthetic fixtures only; no partner evidence is uploaded and no physical result is established.

### 6.9 Reconcile field-trial assignments and outcomes by stratum

The local `reconcile_trial_frame.py` CLI checks a frozen stratum target file, the exact-byte-bound trial assignment list, and a status ledger bound to those assignments. It rejects duplicate or unknown trial references, unknown strata and statuses, undersampled assignments, changed frame/assignment bytes, and duplicate JSON keys. Reports retain counts for `COMPLETED`, `FAILED`, `ABORTED`, `MISSING`, and `EXCLUDED`; failures count as evaluable outcomes, while aborted, missing, excluded, and unaccounted trials remain outside the target count. The deterministic summary distinguishes a complete target count, a target gap, and an incomplete ledger. Twelve focused tests and hosted run `47443947910` passed all required CI jobs on `ccc16e28e5a63bf1c240f1753aa75516710af814`; CI used synthetic fixtures only. A count target does not establish representative sampling, consent, privacy, safety approval, outcome validity, or physical evidence authenticity. The inputs and outputs remain partner-held, and CI uses synthetic fixtures only.

### 6.10 Bind evaluable trials to their episode receipt audits

The trial reconciler can take a partner-held episode-audit index and a local report root. It requires one unique episode audit binding per `COMPLETED` or `FAILED` trial, rejects reuse of an episode ID, binds the index to exact status-ledger bytes and each audit report to its exact bytes, matches the episode manifest ID, and accepts only the explicit `OPERATOR_SUPPLIED_UNVERIFIED` and `LOCALLY_RECOMPUTED_UNSIGNED` audit statuses. It rejects missing, duplicate, unexpected, changed, malformed, traversing, or symlinked audit records. The combined report includes only opaque trial/episode references and digests, not local paths. These caller-supplied unsigned reports can be forged; the cross-link demonstrates consistency, not authorship, WorldOS response authenticity, source authenticity, or representative field evidence. Thirteen focused linkage regressions and the 44-test field-evidence suite pass; hosted run `47447226958` passed all required jobs on `2d6736ac4c10988259e764dc4e38e32b4a6f386f`. CI uses synthetic data only.

### 6.11 Bind episode manifests to frozen study and trial identities

Episode manifests optionally store study_ref and trial_ref as a complete pair. When a manifest is linked to a picking or pilot outcome, the observation endpoint compares both with the actual study and assigned trial/run context; mismatches fail closed. The manifest receipt and local source-byte audit carry the references forward. The trial reconciler then requires the audit report's study reference to match the frozen frame and its trial reference to match the assigned row. This closes a weak link where a local index alone could pair an unrelated, otherwise valid receipt audit to a trial. The references remain operator supplied: they do not authenticate protocol ownership, a WorldOS response, receipt authorship, source origin, consent/privacy/safety approvals, or representativeness. Full local acceptance passed (255 backend tests, 6 skipped; production build; 36 desktop/mobile checks), along with all 45 field-evidence tests. Hosted run `47449688379` passed all three required jobs on `f5abbfb88a2f5617cd50ffe81a46cb4682fcee22`; the standard API-image and Python-lock SBOM artifacts were retained through 2027-03-04. CI used synthetic fixtures only.

### 6.12 Export frozen picking assignments into the field-evidence reconciler

`export_picking_trial_frame.py` converts a saved picking-study API response into deterministic metadata-only frame and assignment inputs. It hashes the canonical frozen study object, treats each finite setup as a stratum with two trials, checks that every setup has exactly one incumbent and one candidate trial, recomputes the API's deterministic trial IDs from the study ID, condition index, and role, and binds assignments to the exact exported frame bytes. Focused regressions cover deterministic export, forged trial-ID rejection, malformed pair rejection, and a complete exporter-to-reconciler flow. Full local platform acceptance passed (255 backend tests, 6 skipped; generated OpenAPI types aligned; production build; 36 desktop/mobile checks) and all 50 field-evidence tests passed. This removes manual copying between the frozen picking checklist and the offline ledger tool. Hosted run `47456646289` passed all three required jobs on the deterministic-ID hardening commit `74a7a0ed384f5761615d4d2d822ed259f8cc5c8d`. The API-image and Python-lock SBOM artifacts are retained through 2027-03-05 with digests `sha256:ffb4327d15c34ca8837aa98743df0e5d1623496351c54d6ddc29a4376f27e5fb` and `sha256:c0828b37c9bc93eef1bf617407046632efdcfb124774e2ce10875e098587ed4d`. CI fixtures are synthetic. The exporter does not authenticate the saved API response, establish a sampling frame, or infer field representativeness; all inputs remain partner-held and claims remain draft-only.

### 6.13 Build the per-trial episode-audit index from local reports

`build_trial_episode_audit_index.py` removes manual transcription of trial references, episode manifest IDs, report paths, and report digests. It scans a trusted partner-held audit directory, derives the index entries from deterministic local audit reports, binds the index to the exact trial-ledger bytes, and requires exactly one report for each `COMPLETED` or `FAILED` trial. It rejects unknown or duplicate trial links, missing reports, duplicate JSON keys, symlinks, and output overwrite. The existing reconciler remains the final check of study/trial binding, report contents, unsigned/unverified status, and exact report bytes. All 57 field-evidence tests pass, including a generated-index-to-reconciler integration regression; full platform acceptance also passed (255 backend tests, 6 skipped; generated OpenAPI types aligned; production build; 36 desktop/mobile checks). Hosted run `47457786764` validated commit `0696630e396f600b519b94f6f92c10d22e65db1a` with all three required jobs and the 57-test field-evidence suite. The API-image and Python-lock SBOM artifacts are retained through 2027-03-05 with digests `sha256:2dec4e392369eca29461aae6de4f371687a5ccd81424b50cad82ba2fb90494a7` and `sha256:bd9ede041c349d5b4da58ac5fc799a9710f65c024fba94a9fc3b10454b75a0a8`. CI fixtures are synthetic. The generated index is caller-supplied metadata: it cannot authenticate the WorldOS response, audit author, source origin, consent/privacy/retention, safety approval, or representativeness; claims remain draft-only.

### 6.14 Preserve terminal trial dispositions in the field-evidence ledger

The picking board now records immutable `FAILED`, `ABORTED`, `MISSING`, or `EXCLUDED` dispositions for assigned trials that lack a complete measurement. A failed disposition must link a physical run and an episode manifest whose study, trial, revision, and setup match the frozen assignment. A recorded measurement maps to `COMPLETED` even when its measured outcome is a physical failure; this keeps lifecycle completion separate from the measured result. The local `export_picking_trial_ledger.py` maps saved board observations and dispositions into a ledger bound to the exact assignment bytes. It omits unresolved trials so reconciliation reports them as unaccounted rather than guessing a reason. Full local acceptance passed (258 backend tests, 6 skipped; generated OpenAPI types aligned; production build; 38 desktop/mobile checks); all 64 field-evidence tests passed, including frame-to-assignment-to-ledger-to-reconciliation coverage. Hosted run `47461698728` passed all three required jobs on `562c765c411757375f18d16a37b8d5f5efe37a5a`; API-image and Python-lock SBOM artifacts are retained through 2027-03-05 with digests `sha256:6419df33dc09e61b6232fdfb4cd6132c24237d055ef2806677db35368a7341c1` and `sha256:83e8c06b0e536ed24a3f0d422e4592e967d887efa1dc8a32ff377b454db48ca6`. The saved API response and disposition remain operator supplied and unsigned; the feature does not establish source authenticity, outcome validity, consent/privacy/retention, safety approval, or representativeness. Claims remain draft-only.

### 6.15 Reserve physical run references across all picking outcomes

The observation and terminal-disposition endpoints use one database table with a unique `(cell, physical_run_ref)` key. Each writer reserves the run in its existing transaction before saving its outcome, so two requests cannot claim the same run in different outcome tables. Repeated writes for the same study and trial can reuse their reservation, while a different trial receives HTTP 409. Before creating a reservation, the API also checks legacy observation and disposition rows so pre-existing references remain protected. Focused coverage verifies same-trial idempotency, conflicting trial ownership, and the end-to-end case where a failed disposition's physical run cannot later be recorded as another trial's measurement. Full local acceptance passed (260 backend tests, 6 skipped; generated OpenAPI types aligned; production build; 38 desktop/mobile checks), and all 64 field-evidence tests passed. Hosted run `47462976618` passed all three required jobs on `9aeff3dd9acf9754c760b3d64ed427b69a08c8a5`; the documentation commit's run `47463308630` also passed all required jobs on `efdd34045f4a499e4b8c971b0b41acb3c556ade8`. Their API-image and Python-lock SBOM artifacts are retained through 2027-03-05. Concurrent claims are now exercised in PostgreSQL by the eight-writer test documented in section 6.16 and validated by hosted run `47464465606`. This is repository-level reference uniqueness, not run authentication or evidence of a valid physical outcome; CI uses synthetic fixtures and claims remain draft-only.

### 6.16 Race-test physical run reservations on PostgreSQL

The PostgreSQL integration suite launches eight writers together against one synthetic `(cell, physical_run_ref)` pair. Each writer uses a separate transaction and claims a different study/trial; the test requires exactly one winner, HTTP 409 for the rest, and a persisted owner matching that winner. This checks database uniqueness behavior on the production database engine rather than relying only on SQLite request tests. The first attempt surfaced a test-placement error; the corrected regression passed in hosted run `47464465606` on `30a2fcc2a3eaefe08f1aaa245463f3074681e38d`, along with platform acceptance and governance/source-pin gates. The API-image and Python-lock SBOM artifacts are retained through 2027-03-05 with digests `sha256:e0b205bb9c87f79a7117a989b8aaf9fe0210dadbf15b4ba214ab1df880fcc5a5` and `sha256:b5a9ce7b897001143d473e1a5c0270ece5e988693b6f1e0fa8b58732ea5ecea0`. Locally the integration test is skipped without `WORLDOS_POSTGRES_TEST_URL`. It establishes database conflict behavior only and makes no physical evidence claim; claims remain draft-only.

### 6.17 Reserve pilot field opportunities in the shared physical-run ledger

Pilot creation now reserves every frozen field-frame reference in the same `physical_run_claims` table used by picking observations and terminal dispositions. A pilot cannot include a run already assigned to a different picking trial, including one whose disposition is `FAILED`. Pilot field submission reasserts the reservation before storing and sealing the field result, which also registers legacy in-flight pilot reservations created before this invariant existed. The regression binds a failed picking disposition to its episode manifest and verifies that pilot creation returns HTTP 409 without persisting a pilot. Five pilot tests pass; full local platform acceptance passed (261 backend tests, 7 skipped; generated OpenAPI aligned; production frontend build; 38 browser checks), all 64 field-evidence tests passed, and all eight labs passed. Hosted run `47465998668` passed PostgreSQL, platform acceptance, and governance/source-pin gates on `8d02badf6effa8e95192ea8d4ea81acbd265912b`; API-image and Python-lock SBOM artifacts are retained through 2027-03-05 with digests `sha256:7e084d91a7d36f8345cc59c4b0f848d8a6f4425470358f015532ebbc4a2581f6` and `sha256:b08ed5e18dffdf506f9c896b5e987d423beaa262b5cf4d7a4e154a73cae0c110`. This prevents repository-level reuse of one run reference across these workflows; CI rows are synthetic, and run references, measurements, operator identity, and physical outcomes remain unauthenticated. Claims remain draft-only.

### 6.18 Export a locally reconcilable pilot field ledger

`export_pilot_field_ledger.py` verifies the nested report and sealed-receipt hashes in an exact saved pilot receipt, matches each report job against its frozen protocol batch, and emits every randomly drawn field opportunity as `COMPLETED` or `MISSING`. Completed rows retain a canonical observation digest and manifest/source-verification status references, while missing rows stay visible. Five focused regressions cover ledger generation and verification, exclusive creation, tampered hashes, out-of-frame observations, duplicate samples, and mismatched episode bindings; the full field-evidence suite passes 69 tests. This gives partner-side evidence bundles a deterministic sample-accounting artifact. Hosted run `47467400557` passed PostgreSQL, platform acceptance, and governance/source-pin gates on `4d3583ea86c5523090ddcf3f021ef2b765cadb3b`; API-image and Python-lock SBOM artifacts are retained through 2027-03-05 with digests `sha256:15a8abf3bff7290b7990501a74e81b589caa0e72656608ed236d21b0b2060f8e` and `sha256:61a41ca889f67bb7a7badecc56a789946ab563d554e323038762c7eca8e470a`. The API response and ledger remain unsigned, operator supplied, and non-authenticating; source bytes, physical outcomes, consent/privacy/retention, and representative sampling remain external. Claims remain draft-only.

### 6.19 Link pilot samples to local episode source audits

`build_pilot_episode_audit_index.py` matches each completed sample with an episode manifest to exactly one passing local source audit on pilot ID, physical run, manifest ID and digest, and source digest. Missing outcomes and observations without a manifest remain in the index as `UNRESOLVED_MISSING_OUTCOME` or `UNRESOLVED_UNLINKED`, forcing an `INCOMPLETE` decision; a linked sample without a matching audit fails index creation. Four focused tests cover a ledger-to-source-audit flow, fully audited `PASS`, unresolved rows, absent or duplicated audits, hash mismatch, and invalid references; the full field-evidence suite passes 73 tests. Full local platform acceptance passed (261 backend tests, 7 skipped; generated OpenAPI aligned; production frontend build; 38 browser checks), all eight labs passed, and source pins plus draft-only claims gates passed. Hosted run `47468913918` passed PostgreSQL, platform acceptance, and governance/source-pin gates on `05bb5857e38df9ffb85f74afcd1dddf1f23553ca`; API-image and Python-lock SBOM artifacts are retained through 2027-03-05 with digests `sha256:ab3cb3946dd7ca6891bab3376fcc4331255082d44d0987a41f8a80feeebaeabc` and `sha256:2629b5d33cb9231be9ab84773057525c0ab72fa5a8f97f68fb423e7394eac8ef`. These checks bind partner-held files internally but do not authenticate the API response, source origin, audit author, physical result, consent/privacy/retention, or sampling frame. Claims remain draft-only.

### 6.20 Verify the complete pilot evidence bundle offline

`verify_pilot_evidence_bundle.py` recomputes the sample ledger from the exact saved pilot receipt, rebuilds the episode/source index from the ledger and current local audit files, and requires both saved derivatives to match their deterministic encodings exactly. It reports `PASS` only when every sample has a matching local source audit; a coherent bundle with a missing outcome or unlinked observation is `INCOMPLETE`, and tampered inputs or stale derivatives fail closed. Three focused regressions cover a complete receipt-to-audit chain, unresolved outcomes, ledger tampering, and audit/index drift; the full field-evidence suite passes 76 tests. Full local acceptance passed (261 backend tests, 7 skipped; generated OpenAPI aligned; production frontend build; 38 browser checks), all eight labs passed, and source pins plus draft-only claims gates passed. Hosted run `47469945054` passed PostgreSQL, platform acceptance, and governance/source-pin gates on `00ec642d3e094a4fa543be74cec0cf4780c72e1c`; API-image and Python-lock SBOM artifacts are retained through 2027-03-05 with digests `sha256:8b60890202c758a75670f374a4ac89d8344f95980a004f6d06c7e8dfdecc0270` and `sha256:ae25eb5c41f97fe215028f5fcf60d69bfb7a060dd25542a1e2230b67b607270c`. This is internal consistency verification of unsigned partner-held files, not authentication, physical outcome validation, or representative sampling. Claims remain draft-only.

### 6.21 Seal partner-held pilot evidence bundle bytes

`verify_pilot_evidence_bundle.py` can produce a canonical seal manifest binding the exact receipt, derived ledger, audit index, and each linked audit-report digest, then sign it with a partner-managed OpenSSH key. Verification recomputes the chain and manifest before checking the exact signer principal against an explicit `allowed_signers` policy. The signature proves possession of the configured key and binds those bytes; it does not establish WorldOS authorship, source origin, physical outcomes, consent/privacy/retention, reviewer qualifications, or representative sampling. An incomplete bundle remains `INCOMPLETE` after signing. The local field-evidence suite passes all 79 tests, including real OpenSSH round-trip and tamper checks; the eight Zero-GPU labs and claims/source-pin gates also pass. Hosted CI run `47509010117` passed all three required jobs on exact commit `e930abae4714ab1ea329051b4e8d6c4c8e18372f`; the opt-in image publication job was skipped. Keep all raw evidence and signing policy partner-held; claims remain draft-only.

## 7. Decisions and tensions to resolve in the architecture

1. **Existing worker support versus a new registry:** There is already an HTTP adapter configuration path. One canonical worker record and protocol should serve `/sim`, `/wam`, `/kernel`, and standalone edge workers.
2. **Mutable fleet state versus immutable evidence:** Fleet state is currently mutable while artifacts are content-addressed. Each transition should append a verifiable event and bind immutable receipts without pretending the mutable projection itself is the evidence chain.
3. **Resume semantics:** Define whether a recovery cycle certifies a whole deployment or only one site/task stratum. The safe default is exact stratum scope; broader unlock requires separate support evidence.
4. **Meaning Review authority:** The governed research-claims source is `papers/findings-ledger.json`; the qualified reviewer identity and authorization policy still require a deployment owner. A receipt is an audit record; claims remain disabled until the human workflow applies the decision.
5. **Certified-decision economics:** Define the denominator, cost source, and time window before displaying a number. Without those, show the calculation inputs and `UNKNOWN`. The [deployment economics procedure](../deploy/economics/README.md) defines a decision as one unique issued passport artifact whose immutable evidence chain binds exact site/task/policy and partner-verified setup; failed/held work stays in the cost numerator. Passport artifacts now hash their declared evaluation scope, but explicitly label it unverified; `ISSUED` alone does not qualify an artifact. Actual cost remains `UNKNOWN` until eligible issuance artifacts and billing exports/meters are reconciled.
6. **Physical episode ingestion:** A metadata-only `POST /api/v1/episodes` binds a site/task, source hash, run and policy/setup references, sampling frame, timestamp, and operator-reported consent/privacy/retention references. Production paired-trial and pilot outcomes must point to a manifest matching their frozen run, site, task, and revision (plus setup for paired trials). The `/episodes` cockpit screen creates manifests and shows the returned unverified statuses; operators copy its ID into a trial outcome. The endpoints reject unknown fields (including media locations), enforce duplicate episode/hash identities per site, and keep the supplied hash, consent, privacy, and retention statuses explicitly unverified. They do not verify source bytes, verify consent, enforce retention, or establish representative field evidence. The [physical-evidence protocol](../deploy/field-evidence/README.md) describes the partner-owned approvals, sampling frame, preregistration, protected source bytes, and review needed before a multi-site result can support a bounded decision. Any future media path still needs an approved storage location, privacy boundary, retention enforcement, and duplicate policy before use.
7. **GPU checkpoint compatibility:** One pinned public WAM/VAE pair has been loaded strictly and compared with the vendored upstream path using actual weights and deterministic CPU inputs. This establishes execution compatibility for that pair only. Manual hosted run `47349737766` verified the pinned source-card and checkpoint hashes before parity. Task quality, GPU deployment, safe control, and field performance require separate evidence.

### 7.1 Physical evidence required before field claims

Use the [consented, representative physical-evidence protocol](../deploy/field-evidence/README.md) before partner collection. It specifies approvals, frozen sampling and analysis, protected source bytes, source-hash verification, manifest binding, and a per-site evidence record. It does not provide these partner-owned inputs or establish any field validation; missing approvals or evidence remain `NOT_RUN`.

## 8. Delivery sequence and acceptance

### Stage 0 — preserve the baseline

- Run all eight deterministic labs.
- Run the existing backend, live API, Next.js build, and desktop/mobile browser gate.
- `vision/verify_platform.sh` prints Python, Node, npm, Playwright, and the selected Chromium binary/version with each acceptance run so local and hosted environment differences remain visible.

### Stage 1 — v5 contracts and persisted engines

- Add worker registration, heartbeat, route decision, failure, and circuit-breaker contracts.
- Add review receipt persistence and hash-chain verification.
- Add recovery submission, lineage validation, fresh kernel cycle, and fail-closed resume.
- Add tests for stale workers, revision mismatch, breaker fallback, tampering, split leakage, budget shortfall, blocked passport, and successful site-scoped recovery.

### Stage 2 — cockpit

- Add `/workers` and `/review`, extend `/fleet` with the recovery path, and keep the existing editorial shell.
- Load all displayed data from API calls. Show the evidence source and unknown states directly.
- Verify 1280×800 and 390×844 viewports, no horizontal overflow, and zero browser console errors.

### Stage 3 — optional model bridge (implemented for one pinned source)

- The optional `gpu`/`gpu-dino` extras and lazy loader are implemented; deterministic CPU parity passed for one public pinned source.
- The manual hosted gate verifies the source card and weight digests, then runs CPU parity without requiring weights or GPU in baseline CI. GPU deployment and task evaluation remain unverified.

### Stage 4 — release

- Run `python3 labs/run_all_labs.py` and `PATH="$PWD/.venv/bin:$PATH" bash vision/verify_platform.sh`.
- Confirm source review flags remain draft-only.
- Commit and push only after the local acceptance gate passes; then verify `WorldOS CI Gate` succeeds on the pushed commit.
- Pin every third-party GitHub Action used by the release and acceptance workflow to a full commit SHA; test that no mutable action tag enters the gate.

### Stage 5 — make production trust roots verifiable

A repo-owned Compose reference stack now wires the API to PostgreSQL and authenticated Prometheus scraping with distinct write and metrics secrets, internal backend/monitoring networks, loopback-only API ingress, a policy-controlled external worker-egress network, and hardened API/Prometheus containers. Prometheus evaluates repository alert rules and sends firing alerts to Alertmanager over the private monitoring network; only Alertmanager joins a separately managed notification-egress network. A reusable Alertmanager example reads webhook URL and bearer token from separate file-backed secrets, and the local acceptance test confirms the receiver rejects unauthenticated delivery and accepts a synthetic authenticated alert. A real approved receiver, destination allowlist, credential lifecycle, and paging delivery remain deployment-owned. This is a repeatable topology, not production proof. The repository now has a cosign-backed verifier for signed SLSA provenance and CycloneDX SBOM attestations, with source/workflow/run/image cross-binding. CI does not publish a signed image, so live registry verification remains `NOT_RUN`. Meaning Review receipts now carry pinned qualification-policy, eligibility, and conflict-check references; the cockpit displays them and the API keeps them in its append-only chain as operator-supplied and unverified. Production writes require deployment-managed OIDC introspection and a reviewer role; qualification and independence remain external. A Docker runtime-image verifier and schema-v5 release check now bind a healthy container's configured repository digest and image revision label to the reviewed build. The report is still operator-supplied and unauthenticated, and the current CI does not publish the production image; live signed registry and runtime evidence remain `NOT_RUN`. PostgreSQL custom dumps can be packaged with a checksum sidecar and encrypted to a deployment-owned age recipient. An OpenSSH signed manifest binds the exact ciphertext digest and size to a principal in a supplied allowed-signers policy; restore can require and verify that signature before decrypting. CI exercises real age and OpenSSH key interoperability with disposable keys and PostgreSQL databases. The recovery runbook now has a versioned JSON packet that hashes minimized staged evidence, checks RPO/RTO against frozen limits and recorded recovery times, and can sign/verify the exact packet bytes against an allowed principal; every report keeps assertions and reviewer qualifications unauthenticated. Real signing-key custody, principal governance, off-host storage/retention, production restore evidence, and qualified independent review remain deployment-owned and `NOT_RUN`. Registry trust, TLS, secret management, site authorization, private telemetry retention, off-host recovery, and physical rollback drills require deployment-owned systems and records. Those checks remain `NOT_RUN` until real configuration and evidence are supplied. Claims remain draft-only until the qualified human updates the governed source.

## 9. Disproof tests for this North Star

The strategic claim is that a unified evidence and decision loop is more useful than disconnected evaluation reports. The claim should be revised or narrowed if a prospective partner pilot finds any of these:

- An ordinary checklist or replay selects equally informative physical trials at the same predeclared budget, with no reduction in decision delay or evidence gaps.
- Operators cannot reproduce a release decision from the stored setup, forecast, outcomes, rules, and receipts.
- A claimed recovery resumes a site with stale, cross-stratum, or tampered evidence.
- Worker routing changes a revision, drops a safety constraint, or reports an estimated cost as measured spend.
- Meaning Review leaves readers unable to distinguish editorial approval from technical certification.
- Field claims remain labeled as representative despite an absent or biased sampling frame.

If the evidence loop does not change the next physical experiment or make a decision more auditable, the platform has not demonstrated its central purpose.

## 10. Source pins and inspection scope

These files were read directly from the repository. On 2026-12-05, source pins were refreshed for the picking disposition API, cockpit, generated contract, status-ledger exporter, related regressions, and field-evidence instructions. The signed-provenance verifier and its regressions were read completely for the current release-trust milestone. `complete_source_read` or `selected_sections_read` records the inspected scope for each local file; the findings ledger was read in full. This review is a synthesis and proposal, not a revalidation of every cited upstream research claim.

| Source | SHA-256 | Inspection scope |
|---|---|---|
| `AGENTS.md` | `fd9b953b7c6204152897cfff85c65d4dc48873fd65ae8c5f2b17f0f94a1a8f34` | `complete_source_read` |
| `vision/NORTH-STAR-VISION.md` | `eb1cdb8d79b795e17e5516fbf56673fa777d750d356d531212397fd82194b195` | `complete_source_read` |
| `vision/SYSTEM-DESIGN-ARCHITECTURE.md` | `2c3be4f38954aebfba61384afbd98f6547e166a973f8ffc8c21a0fcc2edf7c9c` | `complete_source_read` |
| `vision/ADRS-AND-EXTENSION-CHARTER.md` | `aa53995f8c852a61987b5a8e555a9047c35c06026aadf153d84d6086068988d8` | `complete_source_read` |
| `vision/NORTH-STAR-V2-WORLD-KERNEL.md` | `f1edf40db2a4dcf78379dd2239a61046108170bdd29a47e6c3405e0ccd584ef7` | `complete_source_read` |
| `vision/NORTH-STAR-V4-FLEET-GOVERNANCE.md` | `60ea037062ad6b018cbe6a2d1d4789e48c1e790b4d682c93f7d3358d76ee29ad` | `complete_source_read` |
| `vision/PAIRED-PROMOTION-PROTOCOL.md` | `6a7ce3731cff9c0b37f4cce2a537d319c4eac602c3c61ee34a64a42a4f5418ce` | `complete_source_read` |
| `papers/CATALOG.md` | `d85226d69e6ba2b58e12e247b8d4441a3c781e2a4ad5cf6ecabfe12a70d894ea` | `complete_source_read` |
| `papers/findings-ledger.json` | `8f9e837370e2bc1aea03d4478d711a1a6ddb780af26481cd1554d9a8a0bc0288` | `complete_source_read` |
| `papers/COSMO-SMALL-WAM-43-EXPERIMENTS.md` | `b47a094bbfde3957e7966673a496fb78f73bcb6adb207d885f9eb6003da08d60` | `complete_source_read` |
| [Pinned public Cosmo model card](https://huggingface.co/Mandred009/cosmo-wam-so101-stack91-dino/resolve/8c0ca708bd74c0edfea59729b08f84b6c45dcacd/README.md) | `40ad34f339db5607e3abd25a0e22801a9cc02b0f35145928eda05246865c124d` | `complete_source_read` |
| [Pinned public WAM checkpoint](https://huggingface.co/Mandred009/cosmo-wam-so101-stack91-dino/resolve/8c0ca708bd74c0edfea59729b08f84b6c45dcacd/wam.pt) | `2b1725855ff21ad605f9fe599744541f14f4db5dd8618cce57a0889ccd108355` | complete checkpoint loaded for inference |
| [Pinned public VAE checkpoint](https://huggingface.co/Mandred009/cosmo-wam-so101-stack91-dino/resolve/8c0ca708bd74c0edfea59729b08f84b6c45dcacd/vae.pt) | `99fd9702316e537a64394a38e16115bbc74adaa294d056870f5a9b5059d7852f` | complete checkpoint loaded for inference |
| `platform/backend/requirements-prod.lock` | `dfb659297ab0bbb053111490fecc7b9ed252ee58a5622ebeb5d8ee45310c92cb` | `complete_source_read` |
| `deploy/releases/python_lock_sbom.py` | `c0d12aeb2dd0d628c4e4e5d198244485b8afcb32ba40c3213bb8dbde1adbd96f` | `complete_source_read` |
| `deploy/releases/reconcile_image_dependencies.py` | `1f93d033202e41b9f12ef991b891f87a7f0e78ba36f949dd6119fa78ef96fe0d` | `complete_source_read` |
| `deploy/field-evidence/reconcile_trial_frame.py` | `1a510f58bf5accd851c30d4316eca7234340d3a8c64e8fbfb7f79080d00753b6` | `complete_source_read` |
| `deploy/field-evidence/export_picking_trial_ledger.py` | `f5e316420b4e3691ea581bfecaa7f9b02030e60f2839f1fe1c0df156a9c3f635` | `complete_source_read` |
| `deploy/field-evidence/test_export_picking_trial_ledger.py` | `16fb39e6414906b010644d56f0db4597aaa2c5270f99dc0b6f81cc820af7fda0` | `complete_source_read` |
| `deploy/field-evidence/export_pilot_field_ledger.py` | `5a2abbf7e12c478a4d180b4340f14a1b768e330e3ab71bd686c01c7a5c8f0616` | `complete_source_read` |
| `deploy/field-evidence/test_export_pilot_field_ledger.py` | `187cfe63bdd3017105772793646639e29253d6b72fadd985b9f014679674708c` | `complete_source_read` |
| `deploy/field-evidence/build_pilot_episode_audit_index.py` | `3a60ca41b7dcf747a49fdb9e6949deb5abe7ac6507d3692e10f4f5bcff167e4b` | `complete_source_read` |
| `deploy/field-evidence/test_build_pilot_episode_audit_index.py` | `02564522e3782dc058760604b6ed916427233ccffb3e5c53472ab66fb2d48a22` | `complete_source_read` |
| `deploy/field-evidence/verify_pilot_evidence_bundle.py` | `8ddf303e2dfc54fd4dedf168f4651551f73379a46fb32de35bb406c2990152f7` | `complete_source_read` |
| `deploy/field-evidence/test_verify_pilot_evidence_bundle.py` | `25739e285f3af591588f03e76413a9a46899aeca172a4ec5b24a8fa70e1bc3c1` | `complete_source_read` |
| `deploy/field-evidence/build_trial_episode_audit_index.py` | `acce92204db3354f09427341e84f67bc9608a8ad072e48e9d30d0a736d85c610` | `complete_source_read` |
| `deploy/field-evidence/test_build_trial_episode_audit_index.py` | `62c7990db6c0fe8c614ccb55ee48ee9e2639a4b848af89a648072d560461fcd6` | `complete_source_read` |
| `deploy/field-evidence/export_picking_trial_frame.py` | `ba13fe2943c77d4ee119997d1a2a83abb1c33b2006e23976b49ca6f599427365` | `complete_source_read` |
| `deploy/field-evidence/test_export_picking_trial_frame.py` | `63d3577bdcaa9a138493bf4d76b005b9be9a261c8c78cb4eac0e2c7ddeb8ab22` | `complete_source_read` |
| `deploy/field-evidence/test_reconcile_trial_frame.py` | `aaa8ccc3d81e5c1933d227c9db12deed7ddce76e304d7025ac6a9bec5230765f` | `complete_source_read` |
| `deploy/field-evidence/audit_episode_receipt_link.py` | `bae55339b4f4302844bed2ec51f0c09a17d4e882fda3b8d787b32ffb2cfad17c` | `complete_source_read` |
| `deploy/field-evidence/test_audit_episode_receipt_link.py` | `8c522c122ee2458a5a9dae16211e54e6655287cb24e2f5ba9ccc87964ed17644` | `complete_source_read` |
| `deploy/field-evidence/verify_source_files.py` | `9215ebe62d37ba86a1ae45e3bbb3ecd1700ac2aacd90f6c69ec4d5c573ecc2af` | `complete_source_read` |
| `deploy/field-evidence/test_verify_source_files.py` | `2aefe8b1e3ede8398e79b6495862ed519d8bc375253c197472b57a991f9ee06c` | `complete_source_read` |
| `deploy/field-evidence/README.md` | `aeb4c582dd203aeef7b98eabb9d471ff84910d47b77910dde1d2a1f9ab22c8ec` | `complete_source_read` |
| `platform/backend/app/routers/picking.py` | `f58ca9f5093eaac85110193034b28d56455feb3fce03f7e6c96fc1beb3303a17` | `selected_sections_read` |
| `platform/backend/app/routers/pilots.py` | `9164e7ed60f27bdf6bb4d8eceb6810438879633e5cecd846f4030c44068ff5b4` | `complete_source_read` |
| `platform/backend/app/routers/fleet.py` | `d15ad7e34e77e0d36ca8075e336f96ff0f8b1e62d43b9575e899b4b42d5fbb50` | `complete_source_read` |
| `platform/backend/tests/test_fleet.py` | `e21a143f03f3897f31f9c2fc2a6c3175cfa5745013236c0e24e787a908633ef4` | `complete_source_read` |
| `platform/backend/app/routers/episodes.py` | `cf2e95c915e8730e9119eef5106f49bd22872b8418e93553edf45a70b6626e12` | `complete_source_read` |
| `platform/backend/tests/test_episode_manifests.py` | `e14b6eb5cc6a5c61ffa26d59dcb46365636f7125902b9d56fdcd3494d78f1cd7` | `selected_sections_read` |
| `platform/backend/tests/test_picking.py` | `bb357eaf2ec88d67f87e27736e5caacd8f1d203183f0f71b6a2391b9a009a389` | `selected_sections_read` |
| `platform/frontend/src/app/episodes/page.tsx` | `bdbf47bd422fab98189eb344ac56a101aaa5177d6e240b031757069df98f584e` | `complete_source_read` |
| `platform/frontend/src/app/picking/page.tsx` | `20faa894c21843bc5063e34591fa2c6e530b730e7e295cdc84f7b9565f06c6f4` | `selected_sections_read` |
| `platform/frontend/tests/episodes.spec.ts` | `af1177965fe5e18771a1bdfc0eec4dce3c441762ded9821ae1790afbd438887d` | `complete_source_read` |
| `platform/frontend/tests/picking.spec.ts` | `24faf8be59954accaca806de1df3a64c290334e2784c305a1e47d50e9c6a16ee` | `selected_sections_read` |
| `deploy/reviews/README.md` | `d4115e8eb2bfa4a5d8cdc9f3a430f9492c6fa7af5b829d61e26d35c332d3590f` | `complete_source_read` |
| `platform/backend/tests/test_v5_governance.py` | `d9db5df1aae3fff1144f6dce8ce814447dac31f9a11ae33775c108365f257bdd` | `selected_sections_read` |
| `platform/frontend/src/lib/api.ts` | `356cff171af3738d5132ff89d4411aeb0d3f1f479b014ee27528cb8d11ddb7ab` | `complete_source_read` |
| `platform/frontend/src/app/review/page.tsx` | `ab1bcdf1403a62893a740e14511865506bde37a71c42d89bbf01483294df95d0` | `complete_source_read` |
| `platform/frontend/src/lib/schema.ts` | `e1feace26b092899ed2e7fed7d073ab2fe39d4d6be42b24478b4f047b992e61b` | `selected_sections_read` |
| `platform/frontend/tests/v5.spec.ts` | `4cbd35d065732521cc374bea0cc6b21cb24567f796a0d5b6f4fb974fd795f47f` | `selected_sections_read` |
| `deploy/releases/bind_image_sbom.py` | `2b6fd72717b112757117cfb99d2f30d931cc07a606bcd95691027167cff75b4a` | `complete_source_read` |
| `deploy/releases/README.md` | `b1a8806b3e27ccc25de7cc969362c5dc2f8411cb6a7d258dcee1beaacc58db32` | `complete_source_read` |
| `deploy/releases/record.template.json` | `5911511c803f517b1dc92b9c2a279c6e22d116ebdf6d2e463981e24843b10450` | `complete_source_read` |
| `deploy/releases/validate_record.py` | `eec746d0656395f59876d41af50532c832915c21f2ffb007f7662c8d503e3678` | `complete_source_read` |
| `deploy/releases/test_validate_record.py` | `1982745a4e607bbd42a7c928c77dbb9953594c1ca059d9cd74f7986ed040b45a` | `complete_source_read` |
| `deploy/releases/verify_running_image.py` | `a9708f6f8155233cfda0e5625021bef8e295323a5112f89919649c67a5e61696` | `complete_source_read` |
| `deploy/releases/test_verify_running_image.py` | `90aa0a3efda1fbdd5aa58fa4cb73d8889fe2f917c253769d13167e96b818b3e4` | `complete_source_read` |
| `deploy/database/README.md` | `c81757acdc23cc485d53a570eeaa5f645945a491f624b88e8f2c92d4bd8a4a19` | `complete_source_read` |
| `deploy/database/protected_backup.py` | `6c97ae6329c18ef6af9ec3636f401690b35be918e20771b8ecd163aab7659d3f` | `complete_source_read` |
| `deploy/database/test_protected_backup.py` | `64376fc99e92443dfa926cd525dada9f8b1bd31f17bd3d4d0edf022124793af7` | `complete_source_read` |
| `platform/backend/scripts/verify_postgres_backup.sh` | `11e0b149e49fe156b74835583d089fdf98587f4d67e639310fda69ae0cfd2396` | `complete_source_read` |
| `deploy/releases/verify_build_provenance.py` | `204f62d0f99e0a5f7c5e625dfdf74351d25394299d8d5dfc1220c398eefb17cc` | `complete_source_read` |
| `deploy/releases/test_verify_build_provenance.py` | `720a54976b65434c6d2383f6ea72bb1790c537397bc368776bffc35747a2d15a` | `complete_source_read` |
| `deploy/releases/test_release_publication_workflow.py` | `e81567c31b3d218f4edd5b4d7517cc53d5224e85c66c70c84c473910806f7835` | `complete_source_read` |
| `deploy/releases/test_create_slsa_predicate.py` | `5d38637cef41a9e0bc45fb597ab357f5fea763ad4f8cc6843295dfcd5c7bb01a` | `complete_source_read` |
| `deploy/releases/create_slsa_predicate.py` | `ab2ee6d61ddecdfe67222a929ff154c9c3f4e23be274115f8656a5eaa510ef18` | `complete_source_read` |
| `platform/backend/app/main.py` | `b7ad458630d91eb90005925cfeed359e6098345604b5c8f66e1f4c3d31de404b` | `complete_source_read` |
| `platform/README.md` | `d869e54f1ff3e4455002a1344e935d8603ff839dd5b3f59b833eaff41312c4cd` | `complete_source_read` |
| `platform/backend/tests/test_worker_breaker_postgres.py` | `d0cf5ddea718b21e8929197b8d9d29371adb61e94b403d0a2d40dcb63923ded2` | `complete_source_read` |
| `platform/backend/tests/test_request_metrics.py` | `b6f7178290a654e04e96e7f39ec88fe27bc1c5882597bb5cbff94335fb847f18` | `complete_source_read` |
| `platform/backend/app/routers/workers.py` | `a9c8f9054663bbff1d009ac8d5977ec678f38eb2e7fd2cc9fb8ac9b13bc83d3f` | `complete_source_read` |
| `platform/backend/app/worker_route_metrics.py` | `3dd7429e5257ef30f2de2e4a02eb143e5702135bd2cdf9f6fab2a6952ea7c310` | `complete_source_read` |
| `platform/backend/app/db.py` | `37a60334017966344613600ab245fd2746c504fbb2b48279963f50440f31c2a7` | `complete_source_read` |
| `platform/backend/Dockerfile` | `bf97334a7c7264038fd11f1516e784bd59d897a440f015ed8740292c2ddb43ba` | `selected_sections_read` |
| `platform/backend/app/engines/Dockerfile.sandbox` | `c1b68a5f5639003d6f515c23b7a02f583e6b520c7c0fb1b3ab4f03c83be01338` | `complete_source_read` |
| `platform/backend/scripts/production_entrypoint.py` | `7f4be971c0f25d89698c033e878190edb5bf87a3611ac488da041ac36bdc2065` | `complete_source_read` |
| `platform/backend/scripts/verify_production_image.sh` | `d78b70fc56b6120b2723b9d937d2ea145a902c7e2644b40370a371401645e07a` | `selected_sections_read` |
| `platform/backend/tests/test_api_auth.py` | `82303bfd493a389e5ec911a56395930faf7e575c45071904d04afaaa7e35ee3d` | `complete_source_read` |
| `platform/backend/tests/test_production_entrypoint.py` | `23e7ec3a4f11464cf8b95f9722fcb20de90339afa9d0c35cc09765bc42eeb749` | `complete_source_read` |
| `deploy/production/compose.yaml` | `5aaa435e0bdf23785cc41e9e7007be2f6634c659d67679549fdefc69fed80673` | `complete_source_read` |
| `deploy/production/prometheus.yml` | `8b0704fa88d28d71be481063eba83c03a0c2e78d8558fec81e4f06000c9ff3a2` | `complete_source_read` |
| `deploy/production/test_stack.sh` | `64dd4eccc0d439aafd4f4489c295a7758dabe5df84f536be4af82848fd723d4d` | `complete_source_read` |
| `deploy/production/README.md` | `904a3d54b07c3144b76fe43f64e0defbd1d029729629ea96bdd2b4da6fefaf3e` | `complete_source_read` |
| `deploy/production/verify_production_config.py` | `22cb219efd7b6f437594c28b896e332b5f04efe413c8bfb78726ed5b72c797a6` | `complete_source_read` |
| `deploy/production/start.sh` | `90382d290a6c53528abeeb58fbda5a8cbb97be137c4ef3a9b452b05c4c37f506` | `complete_source_read` |
| `deploy/production/alertmanager.yml.example` | `34304dbb51fe85fb30c92112daa335cc634290313a04719d3e9dc47755536859` | `complete_source_read` |
| `.github/workflows/worldos-ci.yml` | `4edf6ebdeacd36c0e9d03d971c696aec69aa8404025d49c7621024b5c949200a` | `complete_source_read` |
| `platform/backend/app/routers/reviews.py` | `10aff2c7cc1843b1d3511e1c6d238d4b212df1d4046a3e4107d1933ed404e8b8` | `complete_source_read` |
| `platform/backend/app/workers/cosmo_http_worker.py` | `78b9a7ed506ea1cb7fee3ef513b45a768e1be68f1233cb31b95f5be8f71c31a7` | `complete_source_read` |
| `deploy/database/verify_recovery_record.py` | `23b37292428e02bd1509c48b0a4383407223f319e4243a0ad7e1387ad1bbb3f4` | `complete_source_read` |
| `deploy/database/test_verify_recovery_record.py` | `d9eb96e86eb5e6b6d3db5edf260184ef564604e49c9f1180bcbb965863b9a126` | `complete_source_read` |
| `deploy/database/recovery-record.template.json` | `9cbf52cc82f776db62e45e01d1a7798bc5bbab8f9e1e831fe45e30b8ea3c0a20` | `complete_source_read` |

`vision/verify_north_star_sources.py` checks each local path and SHA-256 in this table; CI runs it with the findings-ledger and draft-only claims gates. URL-backed source pins are not fetched by this verifier and retain their manually recorded inspection scope. This check detects drift but does not refresh hashes or revalidate the cited upstream research claims.
