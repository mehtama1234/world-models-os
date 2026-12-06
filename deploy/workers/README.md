# Remote worker deployment and acceptance runbook

This runbook prepares an operator to deploy and evaluate remote workers. It is not evidence that a remote mesh has been deployed, independently operated, or validated. Loopback tests and this procedure do not establish field readiness. Do not send actuation requests during connectivity, failover, rotation, or load acceptance.

Register each worker with `protocol_version: 2`; the registry records this value and excludes older or unversioned persisted entries from routing until they are re-registered. Registration is an operator declaration, not a network handshake; the first successful v2 request/response exchange proves protocol compatibility for that request. The bundled worker protocol is HTTPAdapter v2. Every invocation carries a random 32-character lowercase hexadecimal `request_id`, and the worker must echo it in the response; the gateway rejects a response whose ID differs from the current invocation. Upgrade gateways and bundled workers together; v1 workers are not compatible with the v2 gateway. Correlation IDs prevent a delayed response from being accepted for a different in-flight request; HTTPS remains necessary to protect transport integrity and peer authentication.

The repository also includes a non-actuating Docker topology simulation. From the repository root, run `bash platform/backend/scripts/verify_worker_mesh_docker.sh` to exercise authenticated routing, a container-network partition, backup selection, network restoration, and worker-container restart. It uses two containers on one Docker host and a small HTTP protocol fixture. It does not satisfy any separate-host, TLS identity, operator independence, sustained-load, production billing, or physical field acceptance criterion below.

## Entry conditions

The deployment owner records these before starting:

- Gateway and at least two workers on separately administered hosts and network paths. Record who controls each host and the relevant network boundary.
- Supported hardware, worker adapter and immutable revision for every worker, plus the operation each worker will serve.
- Private DNS, TLS termination and certificate ownership, ingress/egress restrictions, and a deployment identity gateway. The gateway can validate a deployment-mounted CA bundle and present a client certificate to HTTPS workers that require mutual TLS. It does not terminate worker-side TLS, provision or rotate certificates, establish enterprise identity, or enforce network egress policy.
- Secret-manager references for the gateway API token, worker admin token, per-worker current tokens, and any bounded prior-token overlap. Never put token values in this record or source control.
- An approved non-actuating probe request, a maintenance window, fault-injection owner, rollback owner, and alert contact.
- A predeclared request rate, concurrency, duration, latency objective, queue limit, failure objective, and billing source with a cost denominator. If any item is unavailable, record it as unknown and do not claim the corresponding gate passed.

## Configure and register

1. Run the gateway in production mode with `WORLDOS_ENVIRONMENT=production`, a deployment-managed `WORLDOS_API_TOKEN`, `WORLDOS_WORKER_ADMIN_TOKEN`, and `WORLDOS_WORKER_AUTH_TOKENS` mapping each worker ID to its token configuration. Set `WORLDOS_WORKER_ALLOWED_HOSTS` to the exact remote hostnames or IP addresses. Use HTTPS endpoints. See [platform deployment details](../../platform/README.md#state-and-deployment).
2. When a worker ingress requires mutual TLS, mount its issuing CA bundle and the gateway client certificate and private key into the gateway as read-only deployment secrets. Set `WORLDOS_WORKER_TLS_CA_FILE`, `WORLDOS_WORKER_TLS_CLIENT_CERT_FILE`, and `WORLDOS_WORKER_TLS_CLIENT_KEY_FILE` to their in-container paths, and set `WORLDOS_REQUIRE_WORKER_TLS=true`. The client certificate and key must be configured together; TLS files are rejected for HTTP endpoints. Configure the worker TLS terminator to require and trust that client identity. Without a custom CA file, the gateway uses the system trust store. Keep private-key rotation and trust-policy review under deployment control.
3. On each worker, configure its matching `COSMO_WORKER_TOKEN`. The standalone HTTP worker exposes `/health` and `/invoke`; make them reachable only through the intended private TLS path. Confirm health from the gateway network and confirm an untrusted host cannot reach the invoke endpoint.
4. Register each worker with the exact worker ID, adapter, revision, endpoint, hardware, supported operations, and declared per-call estimate if one exists. A declared estimate is not billed cost. Set no estimate when the value is unknown.
5. Confirm authenticated heartbeat and ready state. Route only a non-actuating `probe` with adapter, revision, and hardware pinned. Preserve route receipt IDs and the ordered attempt list. Treat gateway-observed duration as a route measurement; worker-reported latency and route estimates are not hardware SLO or billing evidence.

## Exercise faults and recovery

Perform each step with the approved probe only, recording UTC start/end times, injected fault, affected host/path, receipt IDs, alert behavior, and recovery time:

1. Route through each worker while the other remains healthy. Check the selected worker and revision in the receipt.
2. Isolate the preferred worker's network path. Confirm the request falls back only to a compatible registered worker and records ordered attempts. Restore the path and confirm heartbeat and routing recover.
3. Restart a worker process and host in turn. Confirm the other worker remains available, then verify the restarted worker returns to service without manual registry repair. Record any dropped request or manual intervention.
4. Partition the gateway from all workers. Confirm failure is bounded, receipts or external logs capture the failure, alerts fire, and recovery occurs after restoring connectivity. Do not interpret one successful retry as a service-level result.
5. Exercise token rotation using the deployment secret manager: stage the new token on the worker while it accepts the old token through an explicit expiry, configure the same new current token plus that time-bounded previous token on the gateway, switch to the new current token, verify route and heartbeat behavior during overlap, then wait for expiry and confirm the old token is rejected before removing previous-token configuration. Use an overlap no longer than the application's 24-hour limit. Record secret version identifiers only, never values. The Docker mesh regression simulates both peers' overlap and expiry behavior with synthetic credentials on one host; it does not replace this deployment acceptance.
6. Run the frozen load profile across the declared duration. Capture gateway-observed p50/p95/p99 latency, request and error counts, queue depth, capacity rejections, worker restarts, alert delivery, and host/network resource measurements. Capture provider invoices or metering exports for the same window and define the denominator (for example, successful probe calls). Keep missing telemetry and billing values unknown.

The gateway currently accepts at most four in-flight routes per API process and tries at most one additional compatible remote candidate per request. This is not an aggregate cap across API processes. Reconcile replicas, database pool capacity, worker concurrency, and the frozen load profile before the run; stop if the declared safety limits are exceeded.

## Evidence record

Use [`acceptance-record.template.json`](acceptance-record.template.json) as a local packet template. Preserve evidence files beneath a separate evidence root, then run:

```sh
python3 deploy/workers/verify_acceptance_record.py path/to/acceptance-record.json \
  --evidence-root path/to/evidence \
  --report-out path/to/worker-acceptance-report.json
```

With `--report-out`, the checker writes deterministic report bytes with mode `0600` using exclusive creation, refuses overwrite, and prints the report SHA-256. The report binds the exact record and verifier-source SHA-256 values; when review-signature verification is requested, it also binds the assertion, signature, and allowed-signers file digests. The checker rejects duplicate JSON keys, path traversal and symlinks; opens evidence through no-follow directory-relative file descriptors before hashing to avoid a check/reopen race; reads record, assertion, signature, and allowlist inputs from bounded no-follow descriptors; bounds record/evidence sizes; and derives `NOT_RUN`, `HOLD`, or `READY_FOR_INDEPENDENT_REVIEW`. It never emits a technical acceptance `PASS`: `READY_FOR_INDEPENDENT_REVIEW` means all seven operator-reported criteria have complete, byte-matching evidence files, at least two worker entries report distinct deployment and network-path references, those worker deployment references differ from the gateway reference, and the worker entries report distinct host-owner references. These are consistency checks over supplied claims; they do not verify actual host, operator, or path independence. The report sets `assertions_authenticated=false` and `operator_facts_status=OPERATOR_REPORTED_UNVERIFIED`. It does not authenticate the evidence source, principals, host ownership, identity, production conditions, or reviewer qualification. Keep the governed record and raw telemetry under deployment retention and access controls; do not treat a local report as a release or field certificate.

An independent reviewer may create a separate JSON assertion containing exactly `schema_version`, `packet_sha256` (SHA-256 of the exact acceptance-record bytes), `reviewer_principal`, `reviewed_utc` (UTC timestamp ending in `Z`), and `outcome` (`ACCEPT` or `HOLD`). Compute the digest from the final, immutable record bytes and place it in the assertion. Sign those exact bytes in the dedicated namespace, then verify them with the deployment's pinned `allowed_signers` file:

```sh
sha256sum path/to/acceptance-record.json
# Compare the allowlist file with its expected digest from deployment governance:
sha256sum path/to/allowed_signers
# Put the packet digest in review-assertion.json, then set EXPECTED_ALLOWED_SIGNERS_SHA256
# to the separately governed allowlist pin before verification:
ssh-keygen -Y sign -f reviewer_key -n worldos-worker-mesh-review-v1 review-assertion.json
python3 deploy/workers/verify_acceptance_record.py path/to/acceptance-record.json \
  --evidence-root path/to/evidence \
  --review-assertion review-assertion.json \
  --review-signature review-assertion.json.sig \
  --allowed-signers path/to/allowed_signers \
  --allowed-signers-sha256 "$EXPECTED_ALLOWED_SIGNERS_SHA256"
```

Before signing, record the operator principal and, when known, the intended independent reviewer principal in the packet. The verifier requires the assertion's packet digest to match the exact reviewed record bytes and requires the supplied allowlist bytes to match an expected SHA-256 recorded by deployment governance before checking the signature against its asserted principal. It rejects a reviewer principal that equals the packet's operator principal, requires an exact match when the packet names an intended reviewer, and requires `reviewed_utc` to be at or after the packet's `window_end_utc`. The report exposes `reviewer_principal_differs_from_operator_claim=true`, `review_signature_verified`, `signer_principal`, and `review_asserted_outcome`, but keeps `reviewer_identity_qualified=false`, `assertions_authenticated=false`, and `acceptance_decision_issued=false`. These checks compare supplied timestamps and principal strings; they do not establish clock trust, that the key holder is a different person, identity, independence, qualification, or factual correctness.

The template starts with every criterion `NOT_RUN`. Missing or inconclusive evidence must stay `NOT_RUN` or `UNKNOWN`; a failure derives `HOLD`.

The [production release CLI](../releases/README.md) reruns this verifier before a release `PASS`. It consumes the verifier's report from captured process output, validates the report in memory, then writes the deterministic report itself with exclusive creation and mode `0600`. This avoids reopening a child-written report path between verification and release binding. The report digest must still be pinned in the release record; this check does not authenticate operator facts, reviewer identity, or qualification.

| Field | Record |
| --- | --- |
| Acceptance ID and UTC window | `NOT_RUN` until assigned |
| Gateway deployment, host owner, version and configuration digest | `NOT_RUN` |
| Worker IDs, separate host owners, network paths, hardware, adapter revisions | `NOT_RUN` |
| TLS, allowlist and identity-gateway evidence references | `NOT_RUN` |
| Load profile and predeclared SLOs | `NOT_RUN` |
| Fault, partition, restart and recovery steps with receipt/log references | `NOT_RUN` |
| Rotation secret-version IDs, overlap, expiry and old-token rejection result | `NOT_RUN` |
| Latency, queue, error, availability and alert results | `NOT_RUN` |
| Billing source, window, amount and cost denominator | `NOT_RUN` |
| Deviations, interventions, unresolved failures and rollback result | `NOT_RUN` |
| Operator, independent reviewer and decision with evidence references | `NOT_RUN` |

Even a completed run establishes only the recorded deployment, window, load, and probe operation. Physical task validation requires separate consented, representative, multi-site evidence and qualified review; this worker acceptance record cannot establish it. Research and vision claims remain `draft_awaiting_meaning_review` with `claims_allowed=false` until a qualified human completes Meaning Review in the governed source.
