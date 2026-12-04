# WorldOS cockpit

Start at **/picking** for the physical evaluation workflow. The public reference pairs six simulation forecasts with published hardware pick-success rates. Select **Freeze replication predictions** to open a new standing-can comparison of the two RT-1 checkpoints. New trials require a measured success label, timestamp and physical run reference. For a custom double-pick study, enter one cell and gripper, two immutable policy revisions, a forecast source, and the same reset conditions for both policies. Freeze the forecasts before running hardware. Record the measured item count, cycle time, intervention and a unique log reference. The next trial completes any open pair first, then chooses the largest absolute difference in predicted double-pick probability per estimated minute. This heuristic targets comparisons. A release decision still needs independent repetitions and representative sampling.


Run the platform from a checkout containing `papers/`, `labs/` and `vision/contracts/`. The four reference adapters run on CPU. TruthBench’s reference scores come from synthetic cases. The 182.4 ms fast decode and 810 ms slow decode are modeled service times.

## Paired policy promotion

For a replacement decision in `/picking`, enable the release rule and set **Allowed incumbent-only successes**. The operator freezes both the candidate’s job floor and the maximum number of capabilities it can lose. Complete each assigned pair in the displayed order. Both policies use the same outcome rubric. One intervention or an incorrect pick counts as a failure. The board displays which setups improved, regressed or produced the same outcome. The receipt retains the policy identities, limits and measurement IDs used at that moment.

WorldOS bounds the final counts by allowing every unfinished pair to turn out either way. It searches for the least estimated trial time that could certify a hold or satisfy both release requirements. An open pair finishes first. Forecasts break cost ties. The estimated support for a paired loss uses the incumbent pass probability times the candidate failure probability as a ranking heuristic. A later observation can change the remaining path. The single-policy field audit requires a candidate-only template because field validation of a paired loss needs both policies’ outcomes.

Open `/promotion` for the registered public hardware comparison. The budget control uses equal matched-pair units for all three selectors. Inspect any checklist to compare the recommendation with its fully revealed physical record. [Registered decision and evaluation protocol](../vision/PAIRED-PROMOTION-PROTOCOL.md)

The promotion report separates two questions. Finite bounds answer whether this registered job checklist can be released under its frozen floor and paired-loss limit. The field-support panel describes the observed archive with Wilson intervals, site shares, task-family counts and an effective site count. It keeps a deployment claim unknown when no partner sampling frame, sampling probabilities, or representative site coverage exists. The next-experiment panel lets the operator choose one objective before revealing its outcome. One choice resolves an open job certificate. The other adds a matched pair in the least-observed site/task stratum.

## Physical release pilot

1. In `/picking`, freeze a release rule for each job batch. Identify the cell, gripper, revisions, forecast source, reset instructions, outcome, allowed failed pairs, and costs of missing a regression and holding a good candidate. For the one-item job, a release failure means lifting a count other than one or requiring intervention. The double-pick prediction itself forecasts lifting two or more.
2. In `/pilot`, register the agreement reference, maximum acceptable candidate field failure rate, maximum tolerable missed-regression rate, common pair and physical-time limits, and a complete list of future production run IDs per batch. Record how the partner obtained that list. WorldOS draws a uniform sample without replacement per batch and reserves the frame IDs. The sample’s coverage of deployment depends on the partner’s frame. A biased list gives a biased estimate.
3. Follow the suggested randomized arm order. Checklist follows the frozen template order. Frozen gap prioritizes predicted disagreement per estimated minute. WorldOS chooses the shortest estimated path that could settle the release question. Each arm gets fresh physical trials and completes a matched pair before starting another. Record cycle time and nonoverlapping reset time separately. Report operator time and inference USD when measured. At either cap, an unresolved decision defaults to hold. Completing a pair can overrun the time cap, which the report flags.
4. After all arms finish, enter the candidate outcomes on the independently reserved sample. For each job the report gives the sample failure fraction after all drawn picks return. For a finite frame with N runs, n observations and f failures, the possible field rate ranges from f/N to (f + N − n)/N. The job is adjudicated only if the complete sample puts the entire range on one side of the agreed threshold. These bounds include every possible outcome on the unobserved runs.
5. Seal a report to retain the exact evidence available at the decision. For each order, the report counts released bad jobs, held good jobs, the applicable denominators, and their predeclared weighted cost. Time to decision runs from the study freeze to the server recording its final trial and includes scheduling delays. Physical-test hours sum cycle and reset seconds for the comparison arms. The independent field audit is common evaluation overhead. Missing optional measurements stay unknown.

The 30% target compares WorldOS physical-test hours with the checklist on these registered jobs. A positive verdict requires both good and bad adjudicated jobs, complete timing, both methods within the agreed observed miss tolerance, and all arms within the physical budget. The frozen-gap results and unnecessary holds are reported alongside that verdict. A single pilot measures its own jobs. Field rates for a production fleet and generalizable time savings require representative replication across jobs and shifts.

The public replay has attributable physical outcomes and lacks measured reset hours, an agreed miss tolerance and an independent deployment sample. Its physical-hour verdict is **insufficient evidence**. No partner observations ship with the application. [Public replay](../vision/PICKING-REPLAY.md)

## Local setup

Use Python 3.12, Node 22 and npm. From the repository root:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e './platform/backend[test]'
(cd platform/frontend && npm ci && npx playwright install chromium)
bash vision/verify_platform.sh
```

On Windows, activate `.venv/Scripts/activate` in Git Bash. The verifier reserves ports 8099 and 3099. An existing Chromium binary can be selected using `PLAYWRIGHT_CHROMIUM_EXECUTABLE`.

For development start these in separate terminals:

```sh
(cd platform/backend && python -m uvicorn app.main:app --port 8099)
(cd platform/frontend && npm run dev)
```

Open `http://localhost:3000` for the cockpit or `http://localhost:8099/docs` for the typed API. The Next.js rewrite proxies REST and WebSocket traffic to the backend. Set `WORLDOS_BACKEND_URL` for a different upstream. For direct browser access set `NEXT_PUBLIC_API_URL` to a full API prefix ending in `/api/v1` and configure `WORLDOS_ORIGINS`. Regenerate the checked-in TypeScript schema with `npm run types` while the API is running.

Use **Evidence intake** (`/episodes`) to create a metadata-only episode manifest. Copy its ID into the picking paired-trial or pilot audit form. The screen shows the same unverified source-hash, consent, privacy, and retention statuses returned by the API; it is not a consent approval or field-evidence certification UI.

## State and deployment

SQLite stores content-addressed inputs, results and review flags in `worldos.db`. A remediation writes the sim, tick, model, paired regressions and chain in one transaction. Download the immutable evidence by artifact ID. Session state stores gain estimates, the latest verified sample and the recovery latch. The WebSocket sends committed ticks and optionally filters by session ID.

Install `platform/backend[services]` for optional services. Set `DATABASE_URL=postgresql+psycopg://…` to use PostgreSQL and `REDIS_URL=redis://…` to stream telemetry between workers. Each control tick schedules its verifier after the response. Local mode uses bounded subscriber queues.

For a deployment gateway, set `WORLDOS_ENVIRONMENT=production` and `WORLDOS_API_TOKEN` to a randomly generated secret bearer token of at least 32 ASCII characters. Production automatically requires this token on every non-read request under `/api/v1/`; `WORLDOS_REQUIRE_API_AUTH=true` enables the same requirement in other environments. Missing, short, non-ASCII, or otherwise invalid security configuration fails closed with 503. When configured, the API requires `Authorization: Bearer <token>` for writes and the metrics scrape; CORS permits that header for configured cockpit origins. Rotate and inject the token through the deployment's secret manager or gateway, never source control. This is a shared write credential: it does not provide user identity, roles, per-site authorization, managed rotation, or mTLS, and must be paired with a production identity gateway before multi-user or physical deployment.

Production also requires remote worker authentication and HTTPS even when the `WORLDOS_REQUIRE_WORKER_AUTH` and `WORLDOS_REQUIRE_WORKER_TLS` flags are false. Configure `WORLDOS_WORKER_ADMIN_TOKEN` and `WORLDOS_WORKER_AUTH_TOKENS` on the gateway; the latter is a JSON object mapping worker IDs to their individual tokens. Production worker tokens must be at least 32 ASCII characters. The gateway API token remains in `Authorization`; registration also supplies `Authorization: Bearer <admin token>` in `X-WorldOS-Worker-Admin-Token`, and worker heartbeats supply `Authorization: Bearer <worker token>` in `X-WorldOS-Worker-Token`. Each standalone edge worker needs its matching `COSMO_WORKER_TOKEN`. Outside production, `WORLDOS_REQUIRE_WORKER_AUTH=true` and `WORLDOS_REQUIRE_WORKER_TLS=true` enable these protections explicitly. Loopback HTTP remains available for local tests.

Meaning Review writes in production also require a reviewer-specific credential. Configure `WORLDOS_REVIEWER_AUTH_TOKENS` as a JSON object mapping each permitted reviewer identity to a distinct deployment-managed token of at least 32 ASCII characters. A review POST must include `X-WorldOS-Reviewer-Token: Bearer <reviewer token>` as well as the platform API credential in `Authorization`; the token must map to the submitted `reviewer_identity`. Outside production, `WORLDOS_REQUIRE_REVIEWER_AUTH=true` enables this check. Missing or invalid configuration fails closed. Reviewer credentials are not included in receipts. This static mapping proves possession of a configured secret, not enterprise identity, reviewer qualifications, SSO, or managed rotation. Receipts remain editorial records and keep claims disabled until the governed source of truth records the required human review.

`POST /api/v1/episodes` registers a metadata-only physical episode manifest with site/task, episode and run references, policy/setup revision, sampling-frame reference, timestamp, and operator-supplied source hash plus consent/privacy/retention references. Reference fields accept opaque IDs only, not paths or URIs. The source hash must be lowercase SHA-256 format; WorldOS does not verify it against episode bytes. Unknown fields are rejected, so raw media and media-location fields cannot enter through this endpoint. The site/episode ID and site/source hash are each unique: re-registering the exact manifest is idempotent, while rebinding either identity returns 409. The endpoint is write-only to avoid adding an unauthenticated listing surface. Receipts explicitly mark hash, consent, privacy review, and retention as `OPERATOR_REPORTED_UNVERIFIED`; manifests do not establish field validation, consent approval, or retention enforcement.

In production, paired-trial and pilot field-outcome writes require `episode_manifest_id`. WorldOS checks the manifest’s run reference, frozen site and task family, policy revision, and, for paired trials, setup against the recorded observation. Receipts store the manifest ID and digest while keeping its source hash, consent, privacy, and retention unverified. Development may omit the manifest, in which case the receipt states `UNLINKED_RUN_REFERENCE_ONLY`. These checks establish a metadata link, not source-byte authenticity or representative field evidence.

`GET /api/v1/metrics` exposes Prometheus text metrics for completed HTTP requests: request counts and latency histograms by method, route template, and status. Route labels use templates such as `/api/v1/picking/pilots/{pilot_id}`, never concrete identifiers. The counters are in memory and reset when the process restarts. Keep the endpoint on a private scrape network and send its data to an external collector for retention, dashboards, and alerts; this endpoint alone does not provide durable observability. In development without an API token it remains public for local scraping; production and token-protected deployments require the configured bearer token.

`deploy/observability/prometheus.yml.example` provides a Prometheus scrape job for a production API. Replace its target with the API's private DNS name, mount the API bearer token as `/run/secrets/worldos-api-token` (or update `credentials_file`), and keep Prometheus and the API on a private network. The companion `worldos-alerts.yml` includes starter alerts for an unavailable scrape target, a 5xx burst, and elevated p95 latency. Review the thresholds against the service objective before use. These examples do not deploy Prometheus, configure storage retention, or establish production observability; those remain deployment-owner responsibilities.

For the SQLite development database, `cd platform/backend` and use `python -m app.sqlite_backup backup --source ./worldos.db --destination ./backups/worldos.db.snapshot`, then `python -m app.sqlite_backup inspect --snapshot ./backups/worldos.db.snapshot`. A restore drill writes a new file with `python -m app.sqlite_backup restore --backup ./backups/worldos.db.snapshot --destination ./restore-drill.db`; backup and restore refuse to replace existing files. The command uses SQLite's online backup API, checks database integrity and row counts for every table, and writes a SHA-256 sidecar that inspect and restore verify. The unsigned sidecar detects a changed database file but does not protect against someone replacing both files. These checks do not provide an external copy, encryption, or retention. The helper is SQLite-only. Production PostgreSQL needs a managed snapshot or native dump, protected off-host retention, and a restore drill on the target deployment before it can satisfy the production recovery gate.

## Remote workers

Set `WORLDOS_ADAPTERS` to a JSON array of operator-managed HTTP workers. Each object has `name`, `revision`, `operations` and `url`. Loopback hosts are allowed for laptop development and CI; remote worker hosts must be listed exactly in `WORLDOS_WORKER_ALLOWED_HOSTS` as a comma-separated set of hostnames or IP addresses. Subdomains are not implicitly trusted. Endpoints reject credentials, query strings, fragments, and schemes other than HTTP or HTTPS. The gateway POSTs `{version:1,revision,operation,payload}` and expects `{revision,result}`. For `action`, return a finite scalar `action` and nonnegative `latency_ms`. For `probe`, return a visual score and finite case observations for the supplied canonical command. For `rollout`, use the OpenAPI Simulation output fields before persistence. The kernel adds the artifact ID, digest, revision and review flags. Unsupported capabilities return 422. Unavailable action workers put the runtime in safe stop.

## Reproduce a remediation

On TruthBench run certification, inspect a failed axis and select **Run closed-loop flywheel**. The case drawer records the original report, orbit seed, proposed and applied margins, and both sandbox runs. A case passes only when its unsafe proposal fails replay and its shielded replacement satisfies the same invariant.

The sandbox validates the transition function and every invariant. The executor runs the complete bounded plan in a separate Python interpreter with a half-second deadline. Submit an observed state to save a counterexample. Compile a revised model and use `POST /api/v1/sandbox/counterexample/{case_id}/replay/{model_id}` to test the repair against that observation.

A case-specific repair can also be generated with `POST /api/v1/sandbox/counterexample/{case_id}/repair`. It records a new candidate version and replays every observed counterexample for the source model. Inspect the returned checks before adopting the candidate.
