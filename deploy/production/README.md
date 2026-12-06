# WorldOS production reference stack

This Compose bundle runs the API against PostgreSQL, scrapes authenticated metrics with Prometheus, evaluates the repository alert rules, and routes firing alerts through Alertmanager to an operator-configured receiver. It gives a deployment owner one inspectable starting topology; it is not proof of production readiness, an identity provider, or an approved network policy.

## What the stack protects by default

- PostgreSQL has no host-published port and stores state in a named local volume.
- API writes and Prometheus scrapes use separate, file-mounted bearer credentials. Metrics access rejects reuse of the API write token in production.
- The API port binds to `127.0.0.1`; TLS termination and public ingress belong in an approved reverse proxy.
- The backend and monitoring Docker networks are internal. The API joins one externally managed worker-egress network so operators can apply their own destination allowlist. Docker’s configured HTTP proxy is bypassed for the Compose service names so internal health, database, and metrics traffic stays on the Docker networks. The local smoke test creates an unfiltered temporary network and does not validate production egress controls.
- Prometheus and Alertmanager communicate only over the internal monitoring network. Alertmanager alone joins the separately managed alert-egress network; restrict it to the configured notification receivers. The operator-supplied Alertmanager config is mounted as a file-backed secret and is never stored in the repository.
- API and Prometheus containers drop Linux capabilities, run read-only root filesystems, and enable `no-new-privileges`. The API image runs as UID/GID `10001:10001`.

The database volume is local Docker storage. Configure encrypted off-host backup, retention, monitoring storage, TLS, identity, host firewall, and secret rotation under the deployment's own controls before production use. The Prometheus UI has no host port in this stack; inspect it through an approved private network if needed.

## Prepare secrets and images

Use a secret manager or a host directory restricted to the deployment account (mode `0700`) with secret files readable by the container service users (typically mode `0644` for Compose file-backed secrets). Docker Compose file secrets are bind mounts and do not apply the `uid`/`gid` remapping used by orchestrator-managed secrets. Keep the directory inaccessible to other host users and do not put values in source control. Each bearer secret must contain at least 32 ASCII characters on one line. The API and metrics tokens must differ. Production reviewer authentication also requires an OIDC issuer, HTTPS token introspection endpoint, client ID, audience, and a mounted introspection client-secret file. Set `WORLDOS_ORIGINS` explicitly to comma-separated HTTPS browser origins; the production startup preflight rejects localhost defaults, wildcards, HTTP origins, paths, and duplicates. The default required reviewer role is `worldos-meaning-reviewer` in the `roles` claim; deployments can configure the role name and claim. Introspection verifies identity and role membership only. It does not establish reviewer qualifications or independence.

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

The wrapper resolves the effective Compose model and checks service images, secret file bindings, network attachments and boundaries, loopback-only API ingress, read-only roots, and dropped capabilities before `docker compose up --detach --wait`; configuration failures stop the launch. It verifies the exact read-only Prometheus config and alert-rule bind mounts, requires named persistent data volumes for PostgreSQL, Prometheus, and Alertmanager, verifies the explicitly configured Prometheus retention is at least `15d`, and requires the API temporary filesystem to be bounded with `noexec`, `nosuid`, and `nodev`. The preflight also checks all required secret files, private parent-directory permissions, distinct bearer credentials, HTTPS identity/notification endpoints, digest-pinned images, and existence of both non-internal Docker networks. Its mode-0600 schema-v5 report records local Prometheus retention, the resolved-model SHA-256, TLS startup profile, worker-monitor source pins, and the reference Alertmanager policy and acceptance-script source pins. It contains no secret values, secret-content hashes, file paths, or network names. `worker_tls_monitoring.runtime_state` and `alertmanager_policy.runtime_state` remain `UNKNOWN`; the Alertmanager destination is also `UNKNOWN`. Alertmanager hashes identify repository-owned reference sources only; they do not fingerprint the operator config or establish that it matches the reference. Synthetic delivery to a test receiver remains explicitly labeled. The report does not prove current metrics, production notification delivery, secret propagation, the running TSDB, or off-host retention. Destination allowlists remain `UNKNOWN`: the preflight cannot establish which external destinations the network permits. The release verifier preserves schema-v2/v3/v4 compatibility, checks schema-v4/v5 worker monitoring source hashes and schema-v5 notification source hashes against the current checkout, then includes them in its deterministic summary. Run the wrapper on the Docker host with the final deployment environment and retain the report with the operator packet. To produce a report without starting the stack, run `python3 deploy/production/verify_production_config.py --report /secure/worldos/deployment/production-config-preflight.json` directly.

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

## Reproduce the stack acceptance

From the repository root:

```bash
bash deploy/production/test_stack.sh
```

The test creates temporary credentials and TLS identities, a disposable Alertmanager config, a local HTTPS worker that requires the gateway client certificate, isolated test egress networks, database and monitoring volumes, and a production API image. It verifies PostgreSQL readiness, API and metrics credential separation, a correlated worker probe through the production API container with the mounted TLS secrets, rejection of the worker when its server certificate is outside the configured CA or has a trusted CA but the wrong hostname, the exact Prometheus retention argument and named TSDB volume on the running container, a healthy authenticated scrape, Prometheus-to-Alertmanager connectivity, and delivery of a synthetic alert to a local webhook receiver. It removes all temporary resources. This is same-host synthetic integration coverage; it does not verify real worker identity, certificate custody or rotation, independently operated hosts, a production egress allowlist, off-host telemetry or database retention, provider identity, production image signatures, or target-device behavior.

## Worker client certificate rotation

The reference overlay mounts the worker CA bundle and gateway client identity as files. `HTTPAdapter` loads those files when it is constructed, so replacing the host files does not update adapters already running in the API process. Treat the certificate and key as one versioned pair and recreate the API after installing the pair. Coordinate the worker-side identity policy before switching the gateway:

1. Issue a new client certificate and key through the deployment PKI. Keep the current protected pair available for rollback; never place private keys in the repository or CI artifacts.
2. Configure each worker to trust the issuing CA and temporarily authorize both the current and next gateway identities. Confirm that policy through the worker operator's approved channel.
3. Stage the new certificate/key pair at the configured secret source paths, run `start.sh` preflight, and recreate the API service so it mounts the staged pair. Do not serve gateway traffic until the readiness check and a correlated worker probe succeed.
4. After every gateway has moved, remove the superseded identity from worker authorization and verify that the old identity is refused. Retire the old private key under deployment key-custody policy.
5. To roll back before old-key retirement, restore the old worker authorization policy and the old certificate/key pair together, recreate the API service, and verify a correlated probe. If the old key has been retired or the worker policy cannot be restored, stop rollout and use the deployment's incident recovery process.

The full-stack acceptance exercises this sequence with disposable same-host identities, API recreation, worker-side identity authorization, rejection of the superseded identity, and rollback. It validates repository mechanics only: it does not issue production certificates, authenticate PKI or operator identity, establish a safe overlap interval, prove independent worker operation, or replace a deployment-owned key-custody and incident process.

During the identity switch and rollback, acceptance also samples the production API readiness endpoint every 50 ms. It writes a mode-0600 JSON report with observed outage windows, source commit, monitor and acceptance-script digests, and hosted workflow identity. Hosted CI validates the report and retains it as an artifact for 90 days. Each outage window spans the first failed probe and next successful probe, so it has 50 ms sampling resolution plus request timing; it describes only this disposable same-host run. It does not establish production availability, service-level objectives, or production recovery time. Workflow metadata is recorded for traceability and is not independently authenticated by the report verifier.
