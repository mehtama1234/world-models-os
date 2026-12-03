# WorldOS North Star — Execution Status

review_status: "draft_awaiting_meaning_review"  
claims_allowed: false

This is an engineering status ledger for the North Star in [the overall review](OVERALL-NORTH-STAR-REVIEW.md). It tracks implementation and evidence separately. Synthetic fixtures, one-host tests, public replay data, and model execution parity are not field validation.

## Current milestone

**Gateway write authorization — implemented in `2eb92c9`; CI run 26 passed.** When `WORLDOS_API_TOKEN` is set, all non-read `/api/v1/` requests require a constant-time-checked bearer token. `WORLDOS_REQUIRE_API_AUTH=true` fails closed if the token is missing or its setting is invalid; configured tokens must be at least 32 characters. CORS permits the cockpit to send the header. Focused tests cover missing, short, non-ASCII, incorrect, and valid credentials plus read access and browser preflight. This is a shared write credential only; it does not provide user identity, roles, per-site authorization, managed rotation, or mTLS.

The pilot protocol also requires operator-supplied consent, privacy-review, and retention-policy references. Pilot receipts mark consent `OPERATOR_REPORTED_UNVERIFIED`, represent only run identifiers and scalar operator measurements, state raw media is not accepted, and disclose that WorldOS does not enforce retention. References are not approvals or implemented privacy controls.

Latest local gates for `1ea689d`: 112 backend tests (1 skipped), live API smoke checks, production frontend build, 20 desktop/mobile Playwright checks, and all 8 zero-GPU labs passed. The integration test verifies that an unauthenticated TruthBench write is rejected and the same operation succeeds with the configured bearer token. CI run 26 passed for the auth implementation; run 28 passed both platform acceptance and the findings-ledger/zero-GPU gate for the added integration proof. The first verifier attempt could not launch Playwright because Chromium was missing in this refreshed environment; after installing the pinned browser, the full suite passed.

The worker cockpit also retains the previously validated observability milestone: it can query up to 200 persisted routing receipts (25 by default), including failed attempts and local fallbacks. Receipts expose UTC creation time, requested operation and adapter alongside attempted and selected worker, revision, observed latency, fallback reason, safe error category, and estimated cost. A route-metrics endpoint reports nearest-rank latency percentiles, sample count, fallback count, and failures for the recent window. The detailed table and summary use the same selected window. Metrics are labeled as descriptive router measurements, not representative site evidence, and cost per certified decision remains `UNKNOWN`. Unknown budget metrics do not satisfy explicit cost or latency constraints.

| Evidence | Scope |
|---|---|
| `255d1aea` — reject unknown worker metrics under explicit budgets | Backend budget behavior; local suite and pushed CI run passed |
| `018e66b` — expose recent worker route receipts | Bounded history endpoint and worker cockpit; local acceptance passed; pushed CI run 16 passed |
| `451a8ad` — include route identity in worker receipts | Adds operation/adapter to successful and failed receipts; local acceptance passed; CI run 17 passed |
| `3f4cbaf` — expand worker route history window | UTC creation times and a bounded 25/100/200 history selector; local acceptance passed; CI run 21 passed |
| `cb3b9ff` — summarize observed route latency | Adds descriptive nearest-rank latency percentiles and explicit sample/scope fields; local acceptance passed; CI run 23 passed |
| `f33ae34` — align worker metrics history window | Table and summaries share the selected receipt window; local acceptance passed; CI run 24 passed |
| `eb6206a` — record pilot consent and retention references | Makes operator-reported consent/privacy/retention references explicit; all local acceptance gates passed; CI run 25 passed both platform acceptance and findings-ledger jobs |
| `2eb92c9` — gate API writes with gateway bearer auth | Adds optional fail-closed shared bearer authorization for API writes and CORS support; local gates pass; CI run 26 passed both jobs |
| `1ea689d` — exercise authenticated API mutation | Denies an unauthenticated TruthBench write and accepts it with the configured bearer token; all local gates pass; CI run 28 passed both jobs |

## North Star milestone ledger

| Milestone | State | What is established | Remaining acceptance evidence or dependency |
|---|---|---|---|
| V5 governed recovery and review foundation (`dbc313c`, `99bb085`) | Implemented in main | Recovery is evidence-gated; review receipts are hash-bound; claims stay draft-only; workers have persisted registration, routing, and breaker behavior | Human must complete Meaning Review in the governed source of truth. Technical tests do not supply that decision. |
| Optional PyTorch bridge | Execution compatibility checked | A pinned public WAM/VAE pair loaded strictly and matched the upstream sampler exactly on deterministic synthetic input on CPU | A valid, consented task evaluation on a compatible physical setup; safe integration through control safeguards; representative held-out evaluation before any task-performance claim. |
| Federated worker mesh | Protocol and local failover tested | Two loopback workers exercised authenticated registration/heartbeats/inference, circuit-breaker behavior, local fallback, and recovery on one host | Independently operated workers on separate hosts/networks; partition, restart, credential rotation, and sustained load tests; measured billing and end-to-end latency on declared hardware. Deployment operator must provide hosts, secrets, and network policy. |
| Physical multi-site evidence | Not established | The product can freeze paired trials and record identified outcomes and sampling limits | Consented partner sites, approved protocol, representative sampling frames, stable source IDs, privacy/retention terms, trained operators, and measured physical outcomes across the declared sites/tasks/shifts. No synthetic substitute qualifies. |
| Technical release, rollback, recovery | Implemented with deterministic acceptance coverage | Passport gates, evidence chains, fleet thresholds, rollback, and site-scoped recovery are exercised in tests and cockpit flows | Run against real approved deployment telemetry and fresh physical evidence; verify rollback/recovery on the target production topology. |
| Measured economics and service levels | Unknown | Route receipts separate worker-reported from observed worker/route latency and preserve cost estimates | Target-device sustained p50/p95/p99 latency, queue/load profile, cloud/edge bills, utilization, and an agreed certified-decision denominator and billing window. Until supplied, decision cost remains `UNKNOWN`. |
| Production deployment, observability, security | Partial | Optional bearer gate covers API writes; worker endpoint allowlisting, worker authentication, HTTPS policy, safe error categories, route receipts, review hashes, and technical evidence-chain verification exist | Replace shared write token with production identity and per-role/per-site authorization; mTLS or equivalent worker identity; managed secret rotation; enforced network egress; centralized metrics/log retention/alerting; backup/restore and incident/rollback drills. A deployment owner and identity/network configuration are required. |
| Meaning Review | Workflow implemented; human decision outstanding | Review UI/API records reviewer, exact content hash, decision, rationale, time, and receipt chain without changing technical gates | A qualified human reviewer must inspect the governed source and record the decision there. This repository’s research and vision claims must remain `draft_awaiting_meaning_review` with `claims_allowed: false` until that occurs. |

## External inputs required to finish

1. **Partner trial access:** named sites, consent and safety approvals, task/site sampling frames, robot and policy revision IDs, run identifiers, and a person authorized to collect outcomes.
2. **Operational worker mesh:** two independently hosted workers, supported hardware and adapter revisions, deployment-managed tokens, exact host allowlists, TLS identity, and permission to run fault/load tests.
3. **Measured serving economics:** target hardware, workload definition, latency windows, utilization and queue telemetry, invoice/billing inputs, and certified-decision denominator.
4. **Production control plane:** identity provider or gateway authorization model, worker credential lifecycle, network egress enforcement, telemetry destination/retention, and an operator responsible for rollback/restore drills.
5. **Governance:** a human reviewer authorized to complete Meaning Review in the designated source of truth.

These are dependencies, not evidence of completion. Continue implementing and testing repository-owned controls while they are unavailable. Keep unsupported results `UNKNOWN`; do not enable claims or physical release based on this ledger.
