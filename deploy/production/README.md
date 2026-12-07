# WorldOS production reference stack

This Compose bundle runs the API against PostgreSQL, scrapes authenticated metrics with Prometheus, evaluates the repository alert rules, and routes firing alerts through Alertmanager to an operator-configured receiver. It gives a deployment owner one inspectable starting topology; it is not proof of production readiness, an identity provider, or an approved network policy.

## What the stack protects by default

- PostgreSQL has no host-published port and stores state in a named local volume.
- API writes and Prometheus scrapes use separate, file-mounted bearer credentials. Metrics access rejects reuse of the API write token in production.
- The API port binds to `127.0.0.1`; TLS termination and public ingress belong in an approved reverse proxy.
- The backend and monitoring Docker networks are internal. The API joins one externally managed worker-egress network so operators can apply their own destination allowlist. Docker’s configured HTTP proxy is bypassed for the Compose service names so internal health, database, and metrics traffic stays on the Docker networks. The local smoke test creates an unfiltered temporary network and does not validate production egress controls.
- Prometheus and Alertmanager communicate only over the internal monitoring network. Alertmanager alone joins the separately managed alert-egress network; restrict it to the configured notification receivers. The operator-supplied Alertmanager config is mounted as a file-backed secret and is never stored in the repository.
- API and Prometheus containers drop Linux capabilities, run read-only root filesystems, and enable `no-new-privileges`. The API image runs as UID/GID `10001:10001`.

## Mutual TLS for monitoring APIs

The base stack keeps both monitoring APIs on the internal Docker network and does not enable API TLS. To require mutually authenticated TLS on Prometheus and Alertmanager, use the reviewed [`compose.monitoring-mtls.yaml.example`](compose.monitoring-mtls.yaml.example) overlay with the [`start.sh`](start.sh) wrapper. This also switches Prometheus-to-Alertmanager alert delivery to HTTPS with a client certificate; the API scrape of WorldOS remains on its separate authenticated metrics token.

Prepare a private directory with mode `0700`. Copy [`prometheus-web.yml.example`](prometheus-web.yml.example), [`alertmanager-web.yml.example`](alertmanager-web.yml.example), and [`prometheus.mtls.yml.example`](prometheus.mtls.yml.example) into that directory unchanged. Provide protected source files for both server certificate leaves and private keys, a client CA for Prometheus/Alertmanager to verify API clients, a server CA for the collector and Prometheus to verify service endpoints, and a Prometheus-to-Alertmanager client certificate/key signed by the client CA. Server certificates must contain exactly one PEM leaf issued directly by the configured server CA; the Prometheus leaf SAN must include `prometheus` and the Alertmanager leaf SAN must include `alertmanager`. The Prometheus client certificate must be a TLS client certificate issued directly by the client CA. Every certificate must remain valid for at least seven days. Source files must be container-readable, non-writable by group/world, and stored under the private directory.

Set these source variables to absolute paths before starting:

```sh
export WORLDOS_PROMETHEUS_WEB_CONFIG_SOURCE=/secure/worldos/prometheus-web.yml
export WORLDOS_PROMETHEUS_SERVER_CERT_SOURCE=/secure/worldos/prometheus-server.pem
export WORLDOS_PROMETHEUS_SERVER_KEY_SOURCE=/secure/worldos/prometheus-server.key
export WORLDOS_PROMETHEUS_MTLS_CONFIG_SOURCE=/secure/worldos/prometheus.mtls.yml
export WORLDOS_PROMETHEUS_ALERTMANAGER_CLIENT_CERT_SOURCE=/secure/worldos/prometheus-alertmanager-client.pem
export WORLDOS_PROMETHEUS_ALERTMANAGER_CLIENT_KEY_SOURCE=/secure/worldos/prometheus-alertmanager-client.key
export WORLDOS_ALERTMANAGER_WEB_CONFIG_SOURCE=/secure/worldos/alertmanager-web.yml
export WORLDOS_ALERTMANAGER_SERVER_CERT_SOURCE=/secure/worldos/alertmanager-server.pem
export WORLDOS_ALERTMANAGER_SERVER_KEY_SOURCE=/secure/worldos/alertmanager-server.key
export WORLDOS_MONITORING_CLIENT_CA_SOURCE=/secure/worldos/monitoring-client-ca.pem
export WORLDOS_MONITORING_SERVER_CA_SOURCE=/secure/worldos/monitoring-server-ca.pem
export WORLDOS_DEPLOYMENT_REF='deployment://operator/cluster-a/worldos-1'
export WORLDOS_SOURCE_COMMIT='<full-reviewed-git-commit-sha>'
export WORLDOS_API_IMAGE='registry.example/worldos@sha256:<reviewed-image-digest>'
```

Then supply the overlay as the third `start.sh` argument (the second argument remains the optional worker mTLS overlay; use an empty string when omitting it):

```sh
bash deploy/production/start.sh \
  /secure/worldos/deployment/production-config-preflight.json \
  "" deploy/production/compose.monitoring-mtls.yaml.example
```

The wrapper checks the protected input files, exact reviewed web/config profiles, server certificate purpose, SAN and CA chain, Prometheus client certificate purpose and CA chain, and resolved Compose syntax before it starts the stack. When the mTLS overlay is selected, set `WORLDOS_DEPLOYMENT_REF` to the operator's stable deployment reference, `WORLDOS_SOURCE_COMMIT` to the exact 40-character source commit, and `WORLDOS_API_IMAGE` to the immutable image reference; the preflight verifies that these deployment identifiers are present and digest-pinned. It writes a mode-0600 `production-config-preflight.monitoring-api-tls.json` sibling report with certificate and CA fingerprints, deployment binding, and digests of the reviewed overlay and TLS config profiles. That report describes configured trust material only: running endpoint identity, client certificate issuance, trust-root ownership, runtime config state, and source truth remain `UNKNOWN`. The monitoring APIs have no host-published ports; an authorized collector must join the private monitoring network and present a certificate issued by the operator-managed client CA.

Run the runtime collector only from an operator-approved host or temporary container with DNS/network access to the private `prometheus:9090` and `alertmanager:9093` endpoints. It verifies both CA bundles against the protected TLS preflight report, presents the collector's client cert, checks server names and peer certificate fingerprints, and reads only Prometheus config/rules/runtime status plus Alertmanager status. It retains response sizes, SHA-256 digests, HTTP outcomes, timestamps, peer fingerprints, and hashes of loaded config/rule projections; raw API responses and credentials are not written to the report:

```sh
python -m pip install --require-hashes -r deploy/production/monitoring-tools.lock
python3 deploy/production/collect_runtime_monitoring.py \
  --tls-preflight-report /secure/worldos/deployment/production-config-preflight.monitoring-api-tls.json \
  --server-ca-bundle /secure/worldos/monitoring-server-ca.pem \
  --client-ca-bundle /secure/worldos/monitoring-client-ca.pem \
  --client-cert /secure/worldos/runtime-observer-client.pem \
  --client-key /secure/worldos/runtime-observer-client.key \
  --report-out /secure/worldos/deployment/runtime-monitoring-collection.json
```

Protect the evidence directory with mode `0700` and the observer private key with mode `0600`. The report is bounded, mode `0600`, and refuses overwrite. TLS verifies the peer against supplied trust material and the exact fingerprints in the preflight report, but does not establish trust-root ownership, collector identity/qualification, source-system truth, or continuous process state. Accordingly, `runtime_identity` stays `UNKNOWN` and `assertions_authenticated` stays `false` until separately governed and reviewed.

The database volume is local Docker storage. Configure encrypted off-host backup, retention, monitoring storage, TLS, identity, host firewall, and secret rotation under the deployment's own controls before production use. The Prometheus UI has no host port in this stack; inspect it through an approved private network if needed.

## Prepare secrets and images

Use a secret manager or a host directory restricted to the deployment account (mode `0700`) with secret files readable by the container service users (typically mode `0644` for Compose file-backed secrets). Docker Compose file secrets are bind mounts and do not apply the `uid`/`gid` remapping used by orchestrator-managed secrets. Keep the directory inaccessible to other host users and do not put values in source control. Each bearer secret must contain at least 32 ASCII characters on one line. The API and metrics tokens must differ. Set `WORLDOS_ALERTMANAGER_ALLOWED_HOSTS` to a comma-separated list of exact HTTPS webhook hostnames. Preflight rejects wildcard, malformed, duplicate, missing, or nonmatching hosts. This confirms only that the declared webhook host matches the declared list; network egress and live destination reachability remain unverified. Production reviewer authentication also requires an OIDC issuer, HTTPS token introspection endpoint, client ID, audience, and a mounted introspection client-secret file. Set `WORLDOS_ORIGINS` explicitly to comma-separated HTTPS browser origins; the production startup preflight rejects localhost defaults, wildcards, HTTP origins, paths, and duplicates. The default required reviewer role is `worldos-meaning-reviewer` in the `roles` claim; deployments can configure the role name and claim. Introspection verifies identity and role membership only. It does not establish reviewer qualifications or independence.

Build the reviewed API image, or set `WORLDOS_API_IMAGE` to its immutable reviewed image reference. The Compose file requires `WORLDOS_API_IMAGE`. Set `WORLDOS_API_TOKEN_FILE`, `WORLDOS_METRICS_TOKEN_FILE`, `WORLDOS_POSTGRES_PASSWORD_FILE`, `WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE`, `WORLDOS_ALERTMANAGER_CONFIG_FILE`, `WORLDOS_ALERTMANAGER_WEBHOOK_URL_FILE`, and `WORLDOS_ALERTMANAGER_WEBHOOK_TOKEN_FILE` to absolute paths for the mounted secret files. Start from [`alertmanager.yml.example`](alertmanager.yml.example) and customize its grouping and timing policy; keep the destination URL and bearer token in their separate files. Alertmanager's custom integration credentials should be mounted as additional Compose secrets when needed. Set `WORLDOS_REVIEWER_OIDC_ISSUER`, `WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL`, `WORLDOS_REVIEWER_OIDC_CLIENT_ID`, and `WORLDOS_REVIEWER_OIDC_AUDIENCE` for the deployment's provider. Set `WORLDOS_METRICS_RETENTION` explicitly to a Prometheus duration of at least `15d`; the startup preflight verifies this exact value reaches Prometheus and records it in a redacted report. A longer duration needs capacity planning on the target host. The report describes local Prometheus retention only; off-host telemetry retention stays `UNKNOWN`. Optionally set `WORLDOS_REVIEWER_OIDC_REQUIRED_ROLE`, `WORLDOS_REVIEWER_OIDC_ROLE_CLAIM`, `WORLDOS_DATABASE_NAME`, `WORLDOS_DATABASE_USER`, `WORLDOS_API_PORT`, `WORLDOS_PROMETHEUS_PORT`, `WORLDOS_POSTGRES_IMAGE`, `WORLDOS_PROMETHEUS_IMAGE`, `WORLDOS_ALERTMANAGER_IMAGE`, `WORLDOS_EGRESS_NETWORK`, and `WORLDOS_ALERT_EGRESS_NETWORK`.

The repository defaults for PostgreSQL, Prometheus, and Alertmanager are immutable multi-platform manifest digests. Review and intentionally update those pins as part of dependency maintenance; do not replace them with floating tags.

To run the reference stack with mutual TLS to remote workers, set `WORLDOS_WORKER_ALLOWED_HOSTS` to a comma-separated list of exact allowed worker hostnames, and set `WORLDOS_WORKER_TLS_CA_SOURCE`, `WORLDOS_WORKER_TLS_CLIENT_CERT_SOURCE`, and `WORLDOS_WORKER_TLS_CLIENT_KEY_SOURCE` to the absolute paths of the protected source files. Wildcards, invalid hostnames, and duplicate entries are rejected. The overlay passes the host allowlist to the API and the worker TLS files as Compose secrets. It adds only those exact allowlisted hosts and the internal service names to `NO_PROXY` and `no_proxy`, so container proxy settings cannot redirect worker mesh requests. The source files must be container-readable; keep their parent directory private. Then pass the included overlay to the startup wrapper:

```sh
bash deploy/production/start.sh /secure/worldos/deployment/production-config-preflight.json \
  "$PWD/deploy/production/compose.worker-mtls.yaml.example"
```

The wrapper validates the CA and matching client certificate/key, requires every certificate in the worker trust bundle and gateway chain to remain valid for at least seven days, and checks that the gateway leaf permits TLS client authentication. Set `WORLDOS_WORKER_TLS_MIN_VALIDITY_SECONDS` to an integer from 60 seconds through one year to use a different renewal window. OpenSSL must be installed on the operator host when the mTLS overlay is enabled. The redacted preflight report records the configured minimum and the profile check result, but does not authenticate the issuer or certificate identity. The wrapper also resolves the base stack and overlay, checks the exact worker host allowlist and secret targets, rejects unrelated overlay changes, writes the preflight report, and starts using the exact same two Compose files. Configure worker ingress to require and trust the gateway client certificate. Certificate issuance, rotation, remote ingress policy, and remote identity remain deployment responsibilities. Without the overlay, the reference Compose stack does not mount worker TLS secrets.

When the worker mTLS overlay is enabled, authenticated `/api/v1/metrics` also reports the earliest remaining validity in the worker CA and gateway client certificate bundles, the configured renewal window, monitor parse status, and whether mounted TLS file bytes differ from the snapshot taken at API process startup. Labels are fixed to `worker_ca` and `gateway_client`; certificate contents, subjects, and key material are never emitted. Prometheus alerts on parse failures, certificates entering the renewal window, and changed mounted material. The production-stack acceptance checks the rules and runs pinned `promtool test rules` fixtures that verify each alert reaches its firing state. It also makes a harmless whitespace change to the disposable CA file and verifies the resulting Prometheus firing alert reaches the test Alertmanager webhook with the `worker_ca` label and no certificate or credential data. These are isolated mechanics checks; they do not establish production alert destination policy or operator response. A material-change alert is a prompt to follow the deployment's reload policy and verify a correlated worker probe. File-backed Compose secrets may continue exposing the previous inode after an atomic host-side replacement; recreate the API after staging a certificate/key pair and confirm metrics and a correlated probe before retiring the old identity. The metric and alert path does not authenticate the issuer, prove secret-manager propagation, or establish production PKI.

The required hosted acceptance job also runs [`test_telemetry_snapshot_restore.py`](test_telemetry_snapshot_restore.py). It starts the repository-pinned Prometheus image and a pinned synthetic exporter in an isolated disposable Docker network, enables the admin API only on that temporary Prometheus instance, snapshots a known metric, archives the snapshot, and restores it into a separate instance of the same image before querying it and running `promtool tsdb analyze`. The job preserves a mode-0600 JSON report for 90 days, bound to the source commit, workflow run, exact test-script digest, pinned images, and archive digest; report writes refuse to replace an existing file. Before upload, [`verify_telemetry_restore_acceptance.py`](verify_telemetry_restore_acceptance.py) validates the report schema, immutable image references, exact workflow binding, producer-script digest, and synthetic-only claims. The verifier checks structure and binding consistency only; it does not authenticate GitHub metadata or assertions. This exercises archive mechanics only. The fixture is synthetic, provider facts are unauthenticated, and the test does not prove off-host retention, production restoration, or operator recovery readiness. The production Compose stack continues to keep the Prometheus admin API disabled.

Before starting a production stack, set all four image variables (`WORLDOS_API_IMAGE`, `WORLDOS_POSTGRES_IMAGE`, `WORLDOS_PROMETHEUS_IMAGE`, and `WORLDOS_ALERTMANAGER_IMAGE`) to reviewed `repository@sha256:<64-hex>` references. Run the fail-closed syntax preflight and retain its new, mode-0600 JSON report with the deployment packet:

```bash
python3 deploy/production/verify_image_pins.py --report /secure/worldos/deployment/image-pin-preflight.json
```

The report confirms reference syntax and the exact configured values. It does not query a registry, verify signatures or provenance, or prove which images are running; use the release evidence verifier and runtime identity check for those separate gates. The preflight refuses missing/tag-only images and will not overwrite an existing report.

After configuring the secret files, HTTPS reviewer OIDC endpoints, both externally managed egress networks, and all four pinned image references, start through the fail-closed deployment wrapper:

```bash
bash deploy/production/start.sh /secure/worldos/deployment/production-config-preflight.json
```

The wrapper resolves the effective Compose model and checks service images, secret file bindings, network attachments and boundaries, loopback-only API ingress, read-only roots, and dropped capabilities before `docker compose up --detach --wait`; configuration failures stop the launch. It verifies the exact read-only Prometheus config and alert-rule bind mounts, requires named persistent data volumes for PostgreSQL, Prometheus, and Alertmanager, verifies the explicitly configured Prometheus retention is at least `15d`, and requires the API temporary filesystem to be bounded with `noexec`, `nosuid`, and `nodev`. The preflight also checks all required secret files, private parent-directory permissions, distinct bearer credentials, HTTPS identity/notification endpoints, digest-pinned images, and existence of both non-internal Docker networks. Its mode-0600 schema-v6 report records local Prometheus retention, the resolved-model SHA-256, TLS startup profile, worker-monitor source pins, the reference Alertmanager policy and acceptance-script source pins, and a redacted webhook-host allowlist match, count, and digest. It contains no secret values, secret-content hashes, file paths, or network names. `worker_tls_monitoring.runtime_state` and `alertmanager_policy.runtime_state` remain `UNKNOWN`; the Alertmanager destination is also `UNKNOWN`. Alertmanager hashes identify repository-owned reference sources only; they do not fingerprint the operator config or establish that it matches the reference. Synthetic delivery to a test receiver remains explicitly labeled. The report does not prove current metrics, production notification delivery, secret propagation, the running TSDB, or off-host retention. The normalized allowlist digest and match status do not establish that external egress controls implement the same list. External egress policy enforcement remains `UNKNOWN`: preflight cannot establish which destinations the deployment network permits. The release verifier preserves production-preflight schemas 2–5, checks schema-v4/v5/v6 worker-monitor source hashes and schema-v5/v6 notification source hashes against the current checkout, and validates the schema-v6 hostname-match summary before including it in the deterministic release summary. Run the wrapper on the Docker host with the final deployment environment and retain the report with the operator packet. To produce a report without starting the stack, run `python3 deploy/production/verify_production_config.py --report /secure/worldos/deployment/production-config-preflight.json` directly.

## Start and inspect

Create both operator-managed egress networks before starting the stack. Allow the worker network only to approved worker destinations and the alert network only to the configured notification receivers. Then run:

```bash
export WORLDOS_API_IMAGE='registry.example/worldos-api@sha256:<reviewed-digest>'
export WORLDOS_ORIGINS='https://app.example.org'
export WORLDOS_API_TOKEN_FILE='/secure/worldos/api-write-token'
export WORLDOS_METRICS_TOKEN_FILE='/secure/worldos/metrics-scrape-token'
export WORLDOS_POSTGRES_PASSWORD_FILE='/secure/worldos/postgres-password'
export WORLDOS_EGRESS_NETWORK='worldos-worker-egress'
docker network create "$WORLDOS_EGRESS_NETWORK"  # only if the approved network does not already exist
export WORLDOS_ALERT_EGRESS_NETWORK='worldos-alert-egress'
docker network create "$WORLDOS_ALERT_EGRESS_NETWORK"  # only if the approved network does not already exist
bash deploy/production/start.sh /secure/worldos/deployment/production-config-preflight.json
curl --fail http://127.0.0.1:8099/api/v1/ready
docker compose --file deploy/production/compose.yaml ps
```

The local readiness endpoint confirms application database connectivity, PostgreSQL persistence, and API write-auth configuration. Test the authorized write path and the separate metrics credential through the approved local or ingress path before proceeding. To stop containers while preserving data, use `docker compose --file deploy/production/compose.yaml down`; deleting the named volumes deletes local database and metrics history.

## PostgreSQL identifier schema upgrade

The API applies its idempotent PostgreSQL identifier-width migration during startup, after creating missing tables and before serving traffic. It widens `artifacts.id`, `fleet_states.deployment_id`, and `fleet_event_index.deployment_id` to `VARCHAR(160)`. The fleet deployment artifact key includes a 17-character prefix and a 64-character digest, so the previous 80-character limit rejected valid deployments. The reference Compose database user owns these tables. For an externally managed database with a restricted runtime role, apply the same DDL with the deployment's migration role before rolling out this version, then grant the runtime role its normal application access:

```sql
ALTER TABLE artifacts ALTER COLUMN id TYPE VARCHAR(160);
ALTER TABLE fleet_states ALTER COLUMN deployment_id TYPE VARCHAR(160);
ALTER TABLE fleet_event_index ALTER COLUMN deployment_id TYPE VARCHAR(160);
```

The PostgreSQL acceptance test simulates the old widths, executes the startup migration, and verifies that failed fleet recovery rolls back its kernel artifacts. The test does not establish backup validity, database failover, or a production restore drill.

## Reproduce the stack acceptance

From the repository root:

```bash
bash deploy/production/test_stack.sh
```

The test creates temporary credentials and TLS identities, a disposable Alertmanager config, a local HTTPS worker that requires the gateway client certificate, isolated test egress networks, database and monitoring volumes, and a production API image. It verifies PostgreSQL readiness, API and metrics credential separation, a correlated worker probe through the production API container with the mounted TLS secrets, rejection of untrusted and wrong-host certificates, the exact Prometheus retention argument and named TSDB volume, and a healthy authenticated scrape. Pinned `promtool` fixtures verify all three worker TLS alert rules fire. The live stack changes the disposable CA file, observes the material-change alert reach the test receiver, restores the exact original bytes, verifies the metric and Prometheus alert clear, and observes one redacted resolved notification. It then corrupts the mounted CA and verifies the API monitor reports an unparsable bundle, Prometheus evaluates monitor-unavailable, and Alertmanager delivers firing and resolved notifications. Finally, it mounts a separate valid one-day CA inside the 48-hour renewal window, verifies the runtime expiry metric and Prometheus renewal-required alert, and observes redacted firing and resolved notifications at the same receiver. It holds monitor-unavailable active across multiple disposable grouping intervals to verify Alertmanager does not repeat the firing notification, then induces that same condition after recovery and verifies a fresh firing/resolved pair. It also stops the disposable webhook receiver while monitor-unavailable fires, confirms no delivery while stopped, restarts the receiver, and verifies Alertmanager retries the active firing notification once before the resolved event. Finally, it restarts Alertmanager with the monitor-unavailable alert active, verifies the named data volume preserves notification state without a duplicate firing, and observes the resolved event after restoring the exact CA bytes. It creates a mode-0600 receipt containing only event counts, source digests, commit/run bindings, and synthetic-scope limits; it never includes webhook payloads or secret values. CI verifies and preserves the receipt as a 90-day artifact. The acceptance then launches separate digest-pinned Prometheus and Alertmanager containers on an internal-only Docker network, generates disposable server/client CAs, collects the actual mTLS API projections from an observer container, and reconciles their loaded config and rule semantics with the exact mounted bytes. This verifies the supported Prometheus/Alertmanager default normalization and reconciliation plumbing without retaining raw API bodies. For bounded acceptance time, only the disposable Prometheus copy shortens the renewal alert hold from five minutes to one minute; its expression and labels remain unchanged. The disposable Alertmanager config shortens grouping intervals while retaining the four-hour repeat interval. It removes all temporary resources. This is same-host synthetic integration coverage; it does not verify real worker identity, certificate custody or rotation, independently operated hosts, a production egress allowlist, off-host telemetry or database retention, provider identity, production image signatures, or target-device behavior.

### Live semantic-reconciliation receipt

The container-backed acceptance writes `WORLDOS_MONITORING_SEMANTICS_ACCEPTANCE_REPORT_OUTPUT` when set. The output must be a new file in an existing mode-0700 directory; the receipt is mode 0600 and creation fails if the target already exists. It contains only the source commit, repository and hosted run binding; acceptance-script, observer-image, staged config/rule, TLS preflight, response and peer-certificate digests; semantic match decisions; bounded HTTP status/response sizes; collection times; pinned Prometheus/Alertmanager image references; and explicit synthetic-scope limits. Raw configuration, API bodies, alert names/expressions, credentials, and private keys are excluded. The WorldOS CI PostgreSQL integration job retains this receipt as a run-specific artifact for 90 days. It proves same-host disposable API reconciliation only. It does not authenticate the runtime identity, trust-root owner, observer qualification, production deployment, or field outcome.

After the main `WorldOS CI Gate` run succeeds, [`verify-monitoring-artifact.yml`](../../.github/workflows/verify-monitoring-artifact.yml) downloads that exact run's receipt, checks the completed run and required jobs with GitHub's Actions API, verifies the unique artifact name/run/commit/SHA-256 archive digest, and revalidates the receipt's contents and acceptance-script digest. The follow-up writes a deterministic verification report and a prepared schema-v6 release record containing report and exact-CI evidence references. The release record remains `NOT_RUN`; both `exact_commit_ci` and `private_telemetry_and_alerting` remain `NOT_RUN` until the ordinary release checks independently run. GitHub's artifact metadata is unsigned API data, and the report keeps `assertions_authenticated=false` and production identity false. The receipt's synthetic same-host scope cannot satisfy production telemetry, human review, or field-evidence requirements.

## Worker client certificate rotation

The reference overlay mounts the worker CA bundle and gateway client identity as files. `HTTPAdapter` loads those files when it is constructed, so replacing the host files does not update adapters already running in the API process. Treat the certificate and key as one versioned pair and recreate the API after installing the pair. Coordinate the worker-side identity policy before switching the gateway:

1. Issue a new client certificate and key through the deployment PKI. Keep the current protected pair available for rollback; never place private keys in the repository or CI artifacts.
2. Configure each worker to trust the issuing CA and temporarily authorize both the current and next gateway identities. Confirm that policy through the worker operator's approved channel.
3. Stage the new certificate/key pair at the configured secret source paths, run `start.sh` preflight, and recreate the API service so it mounts the staged pair. Do not serve gateway traffic until the readiness check and a correlated worker probe succeed.
4. After every gateway has moved, remove the superseded identity from worker authorization and verify that the old identity is refused. Retire the old private key under deployment key-custody policy.
5. To roll back before old-key retirement, restore the old worker authorization policy and the old certificate/key pair together, recreate the API service, and verify a correlated probe. If the old key has been retired or the worker policy cannot be restored, stop rollout and use the deployment's incident recovery process.

The full-stack acceptance exercises this sequence with disposable same-host identities, API recreation, worker-side identity authorization, rejection of the superseded identity, and rollback. It validates repository mechanics only: it does not issue production certificates, authenticate PKI or operator identity, establish a safe overlap interval, prove independent worker operation, or replace a deployment-owned key-custody and incident process.

During the identity switch and rollback, acceptance also samples the production API readiness endpoint every 50 ms. It writes a mode-0600 JSON report with observed outage windows, source commit, monitor and acceptance-script digests, and hosted workflow identity. Hosted CI validates the report and retains it as an artifact for 90 days. Each outage window spans the first failed probe and next successful probe, so it has 50 ms sampling resolution plus request timing; it describes only this disposable same-host run. It does not establish production availability, service-level objectives, or production recovery time. Workflow metadata is recorded for traceability and is not independently authenticated by the report verifier.
