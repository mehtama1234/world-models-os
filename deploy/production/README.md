# WorldOS production reference stack

This Compose bundle runs the API against PostgreSQL and scrapes authenticated metrics with Prometheus. It gives a deployment owner one inspectable starting topology; it is not proof of production readiness, an identity provider, or an approved network policy.

## What the stack protects by default

- PostgreSQL has no host-published port and stores state in a named local volume.
- API writes and Prometheus scrapes use separate, file-mounted bearer credentials. Metrics access rejects reuse of the API write token in production.
- The API port binds to `127.0.0.1`; TLS termination and public ingress belong in an approved reverse proxy.
- The backend and monitoring Docker networks are internal. The API joins one externally managed worker-egress network so operators can apply their own destination allowlist. Docker’s configured HTTP proxy is bypassed for the Compose service names so internal health, database, and metrics traffic stays on the Docker networks. The local smoke test creates an unfiltered temporary network and does not validate production egress controls.
- API and Prometheus containers drop Linux capabilities, run read-only root filesystems, and enable `no-new-privileges`. The API image runs as UID/GID `10001:10001`.

The database volume is local Docker storage. Configure encrypted off-host backup, retention, monitoring storage, TLS, identity, host firewall, image-digest pinning, and secret rotation under the deployment's own controls before production use. The Prometheus UI has no host port in this stack; inspect it through an approved private network if needed.

## Prepare secrets and images

Use a secret manager or a host directory restricted to the deployment account (mode `0700`) with secret files readable by the container service users (typically mode `0644` for Compose file-backed secrets). Docker Compose file secrets are bind mounts and do not apply the `uid`/`gid` remapping used by orchestrator-managed secrets. Keep the directory inaccessible to other host users and do not put values in source control. Each bearer secret must contain at least 32 ASCII characters on one line. The API and metrics tokens must differ. Production reviewer authentication also requires an OIDC issuer, HTTPS token introspection endpoint, client ID, audience, and a mounted introspection client-secret file. The default required role is `worldos-meaning-reviewer` in the `roles` claim; deployments can configure the role name and claim. Introspection verifies identity and role membership only. It does not establish reviewer qualifications or independence.

Build the reviewed API image, or set `WORLDOS_API_IMAGE` to its immutable reviewed image reference. The Compose file requires `WORLDOS_API_IMAGE`. Set `WORLDOS_API_TOKEN_FILE`, `WORLDOS_METRICS_TOKEN_FILE`, `WORLDOS_POSTGRES_PASSWORD_FILE`, and `WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE` to absolute paths for the mounted secret files. Set `WORLDOS_REVIEWER_OIDC_ISSUER`, `WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL`, `WORLDOS_REVIEWER_OIDC_CLIENT_ID`, and `WORLDOS_REVIEWER_OIDC_AUDIENCE` for the deployment's provider. Optionally set `WORLDOS_REVIEWER_OIDC_REQUIRED_ROLE`, `WORLDOS_REVIEWER_OIDC_ROLE_CLAIM`, `WORLDOS_DATABASE_NAME`, `WORLDOS_DATABASE_USER`, `WORLDOS_API_PORT`, `WORLDOS_PROMETHEUS_PORT`, `WORLDOS_POSTGRES_IMAGE`, `WORLDOS_PROMETHEUS_IMAGE`, `WORLDOS_METRICS_RETENTION`, and `WORLDOS_EGRESS_NETWORK`.

Before a real deployment, pin PostgreSQL and Prometheus to reviewed immutable image digests. The version-tag defaults are for the deterministic acceptance environment, not a supply-chain decision.

## Start and inspect

Create the operator-managed egress network before starting the stack. Then run:

```bash
export WORLDOS_API_IMAGE='registry.example/worldos-api@sha256:<reviewed-digest>'
export WORLDOS_API_TOKEN_FILE='/secure/worldos/api-write-token'
export WORLDOS_METRICS_TOKEN_FILE='/secure/worldos/metrics-scrape-token'
export WORLDOS_POSTGRES_PASSWORD_FILE='/secure/worldos/postgres-password'
export WORLDOS_EGRESS_NETWORK='worldos-worker-egress'
docker network create "$WORLDOS_EGRESS_NETWORK"  # only if the approved network does not already exist
docker compose --file deploy/production/compose.yaml up --detach --wait
curl --fail http://127.0.0.1:8099/api/v1/ready
docker compose --file deploy/production/compose.yaml ps
```

The local readiness endpoint confirms application database connectivity, PostgreSQL persistence, and API write-auth configuration. Test the authorized write path and the separate metrics credential through the approved local or ingress path before proceeding. To stop containers while preserving data, use `docker compose --file deploy/production/compose.yaml down`; deleting the named volumes deletes local database and metrics history.

## Reproduce the stack acceptance

From the repository root:

```bash
bash deploy/production/test_stack.sh
```

The test creates temporary credentials, a disposable external Docker network, database and Prometheus volumes, and a production API image. It verifies PostgreSQL readiness, rejects unauthenticated writes, accepts a test write with the API token, rejects the API token for metrics, accepts the separate metrics token, and waits for Prometheus to report the API target `up`. It removes all temporary resources. This verifies container wiring and local protocol behavior; it does not verify a real reverse proxy, external egress allowlist, off-host backup, provider identity, TLS certificates, production image signatures, or target-device behavior.
