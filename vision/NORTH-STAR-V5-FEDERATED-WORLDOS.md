# WorldOS v5 — Federated Edge Workers, Recovery, and Meaning Review

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

## North Star extension

WorldOS v4 can stop a rollout when a site fails, preserve the reason, and plan what to collect next. WorldOS v5 makes that stop recoverable: new physical pairs are ingested with their lineage, a fresh kernel cycle is run, and the site resumes only when the new evidence chain passes. A worker mesh routes simulation and action requests to available compute while recording the revision, measured latency, and estimated cost. A human meaning review records editorial decisions without changing technical certification.

This is an architecture proposal. Numbers inherited from existing pinned evidence remain scoped to those sources; router costs are estimates unless measured billing data is supplied. Missing deployment sampling frames remain `UNKNOWN`.

## 1. Federated worker registry and SLA router

Expose `/workers` and `/api/v1/workers/*`. A worker registration pins a unique worker ID, adapter, revision, endpoint, declared hardware class, supported operations, and price basis. Heartbeats record observed time, readiness, queue depth, and measured latency. Registry reads derive freshness from the latest persisted heartbeat; stale workers are unhealthy. Invocation requests pin both adapter and revision. A revision mismatch is a hard rejection. Loopback endpoints are allowed for development; remote hosts require an exact `WORLDOS_WORKER_ALLOWED_HOSTS` entry. Credentials, query strings, fragments, and non-HTTP(S) schemes are rejected. Production deployments still need network egress controls and authenticated worker identity.

The router ranks healthy, compatible workers by requested latency budget, hardware needs, queue depth, and estimated spend. When a request sets a cost or latency budget, candidates with unknown measurements do not count as meeting that budget. The deterministic local kernel is always an available zero-GPU fallback for supported operations. Edge workers may use the existing `HTTPAdapter v1` `/health` and `/invoke` contract. Remote GPU workers use the same contract and are never required by local CI. A per-worker circuit breaker opens after repeated transport or server failures and admits a probe after a cooldown; successful probes close it. Every attempted route records candidate workers, attempted and selected workers, pinned revision, worker-reported latency, observed worker and end-to-end route durations, fallback reason and safe error category, and cost estimate. The legacy `latency_ms` field remains the worker-reported value. A 502 response includes the persisted failed-route receipt identifier when no compatible fallback exists.

The acceptance suite now starts two separate loopback HTTP workers, registers them with an operator token, authenticates their heartbeats and inference calls with worker tokens, stops the preferred worker, verifies local fallback during its three-failure breaker trip, and confirms routing resumes on the second worker. Existing remote records are rechecked against the active endpoint policy and quarantined when they no longer meet the configured auth/TLS requirements. These tests exercise the wire protocol and failover behavior on one host. They are not evidence of multi-host partition tolerance or measured fleet economics.

The HTTP worker supports bearer authentication through `COSMO_WORKER_TOKEN`. The router reads outbound tokens from the deployment secret `WORLDOS_WORKER_AUTH_TOKENS`, either as a legacy JSON mapping from worker IDs to non-empty ASCII current tokens or as a mapping to `{ "current": "...", "previous": { "token": "...", "expires_at": "...Z" } }`. The previous token is accepted only for heartbeats and worker invocation until its explicit timezone-aware expiry, capped at a 24-hour overlap; routed calls use only the current token. The edge worker can accept that same bounded overlap through `COSMO_WORKER_PREVIOUS_TOKEN` and `COSMO_WORKER_PREVIOUS_TOKEN_EXPIRES_AT`, alongside its current `COSMO_WORKER_TOKEN`. Operators can stage the edge's new current token first, then switch the gateway current token while both sides temporarily accept the old token; remove the old token after the shared expiry. Tokens are not accepted in registration requests or stored with worker records; the registry only reports whether a current token is configured. Set `WORLDOS_REQUIRE_WORKER_AUTH=true` in both the router and worker process to reject tokenless registration/routing, require an operator bearer token (`WORLDOS_WORKER_ADMIN_TOKEN`) for registration, authenticate worker heartbeats with each worker's configured tokens, and prevent a worker from starting without its current token. This also requires HTTPS for non-loopback endpoints so bearer tokens are not sent in cleartext. `WORLDOS_REQUIRE_WORKER_TLS=true` can independently require HTTPS. Exact host allowlisting remains required. These controls are opt-in for local development. They do not provide mTLS identity, managed secret distribution, or API authorization for the broader platform's other endpoints.

Report estimated cost per 1,000 certified decisions only when both per-invocation cost and the certified-decision denominator are present. Otherwise return `UNKNOWN` with the missing inputs. The existing ~100 ms ten-step Cosmo figure is a hardware-specific source claim, not a local SLA guarantee.

## 2. Closed-loop fleet rollback recovery

The recovery path is `HALTED_ROLLBACK → ingest fresh pairs → verify split lineage → run fresh kernel cycle → verify SHA-256 chain → resume site`. A recovery submission names the rolled-back site and task stratum, includes immutable source episode IDs and hashes, and carries separate train and validation manifests. Duplicate source lineage across splits blocks the request. The proportional training budget is `unique train demos × target steps per demo`; default target is 2,400 steps per demo, with undertraining risk treated as a blocking condition.

The recovery cycle uses the existing `/kernel/cycle` engine and persisted stage artifacts. The resume request names a sealed picking decision receipt; the backend verifies its `RELEASE` state, candidate revision, and site, then verifies that submitted run references resolve to persisted observations in that receipt. The site sampling-frame flag is derived from the deployment's persisted passport. Resume is allowed only if the new cycle chain verifies, its passport is `ISSUED`, and its `chain_valid` result is true. Otherwise the deployment stays halted. This mechanism does not infer site representativeness from a successful cycle.

## 3. Human Meaning Review and governance ledger

Expose `/review` and `/api/v1/reviews/*` for research entries and physical release passport wording. A review receipt binds target type and ID, the content SHA-256 presented to the reviewer, decision (`Accept`, `Revise`, or `Reject`), reviewer identity, rationale, timestamp, and previous receipt hash. Receipts form an append-only SHA-256 chain backed by SQLite artifacts.

In production, review writes require a separate deployment-managed reviewer credential mapped to the submitted reviewer identity (`WORLDOS_REVIEWER_AUTH_TOKENS`, sent through `X-WorldOS-Reviewer-Token`). This is an additional possession check, not enterprise identity, SSO, or reviewer qualification. The research ledger and this vision retain `draft_awaiting_meaning_review` and `claims_allowed: false` until a human completes review in the governed source of truth. An API receipt documents the human decision; it does not silently rewrite source files. Meaning approval does not issue a passport or override any technical gate. Technical certification continues to derive from persisted evidence and chain verification.

## 4. Optional PyTorch bridge

Install `pip install '.[gpu]'` for PyTorch inference, or `pip install '.[gpu-dino]'` for checkpoints trained with DINOv2. Set `COSMO_CHECKPOINT_DIR` to a directory with the upstream export format (`wam.pt` and `vae.pt`); model loading is lazy and GPU is selected only when CUDA is available (override with `COSMO_DEVICE`). `POST /api/v1/torch/action` accepts the checkpoint's instruction, exactly `history_len` RGB frames at the configured image size, the last `history_len - 1` action vectors, and the current state. A caller-supplied seed makes the sampler repeatable. It returns the sampled action chunk, latency, device, checkpoint-backed flag, loaded revision, and combined SHA-256 fingerprint of the checkpoint files. The response also fixes `physical_actuation_allowed: false`, `safety_gate_status: "NOT_APPLIED"`, and `field_validation_status: "NOT_ESTABLISHED"`. The endpoint does not pass through the scalar safety controller or qualify a physical release. The deterministic calibrated adapter remains the default and the complete local/CI path. Installing the base package never imports PyTorch.

The bridge uses `torch.load(..., weights_only=True)`, strict state-dict loading, the pinned WAM sampler, and the exported checkpoint statistics and diffusion schedule. Only the policy sampler is exposed; world/joint generation remains unavailable through the action API. Missing files, an unsupported checkpoint, missing optional dependencies, device errors, or incompatible inputs fail explicitly. No random or calibrated outputs are labeled as checkpoint-backed.

### Checkpoint execution validation

The `gpu-dino` path was exercised on CPU using the public SO-101 stacking checkpoint at Hugging Face revision `8c0ca708bd74c0edfea59729b08f84b6c45dcacd`. The checkpoint pair loaded with strict state-dict checks. For a deterministic all-zero synthetic observation (8 RGB frames at 256×256, seven zero past actions, zero six-joint state, saved task instruction, seed 0), the bridge action chunk matched the upstream `run_so101.py` preprocessing and `wam_sample` path exactly (maximum absolute difference 0.0) and repeated identically. This checks execution compatibility only; the blank input is not a valid task trial, and the result says nothing about task success or safe robot behavior. Reproduce with `COSMO_CHECKPOINT_DIR=/path/to/checkpoint HF_HOME=/path/to/hf-cache pytest -q platform/backend/tests/test_torch_bridge_checkpoint.py` after installing `.[gpu-dino]`.

## Evidence and limits

The existing kernel, fleet, acquisition, and HTTP worker implementations are the engineering sources for these interfaces. The repo's current v4 acceptance suite is the baseline. The source catalog and findings ledger remain SHA-256-pinned. Missing partner sampling frames, production site coverage, and billed GPU costs stay `UNKNOWN`.

### Source pins inspected for this proposal

| Source | SHA-256 | Inspection scope |
|---|---|---|
| [Vendored WAM source](../papers/sources/cosmo-small-wam/wam.py) (from upstream commit `c2810deeaf2309c9f2a118e41c179738ea88be09`) | `596933784c45a2b7d013c52ba88016ff982c1346257aa22e9c5503ee9a5840fc` | complete source read |
| [Vendored VAE model](../papers/sources/cosmo-small-wam/vae_model.py) (from upstream commit `c2810deeaf2309c9f2a118e41c179738ea88be09`) | `6579770c877bcaf5490b474af141ab23c2dc93e2cc5100b0e87a9cf242c0a0ba` | complete source read |
| [Vendored DINO encoder](../papers/sources/cosmo-small-wam/dino.py) (from upstream commit `c2810deeaf2309c9f2a118e41c179738ea88be09`) | `49c5020db37434f9da31cbd07b702c6fc68213821c758778760d428e97234136` | complete source read |
| [Public WAM checkpoint](https://huggingface.co/Mandred009/cosmo-wam-so101-stack91-dino/resolve/8c0ca708bd74c0edfea59729b08f84b6c45dcacd/wam.pt) | `2b1725855ff21ad605f9fe599744541f14f4db5dd8618cce57a0889ccd108355` | complete checkpoint loaded for inference |
| [Public VAE checkpoint](https://huggingface.co/Mandred009/cosmo-wam-so101-stack91-dino/resolve/8c0ca708bd74c0edfea59729b08f84b6c45dcacd/vae.pt) | `99fd9702316e537a64394a38e16115bbc74adaa294d056870f5a9b5059d7852f` | complete checkpoint loaded for inference |
| [Public checkpoint card](https://huggingface.co/Mandred009/cosmo-wam-so101-stack91-dino/resolve/8c0ca708bd74c0edfea59729b08f84b6c45dcacd/README.md) | `40ad34f339db5607e3abd25a0e22801a9cc02b0f35145928eda05246865c124d` | complete source read |
| `vision/NORTH-STAR-V4-FLEET-GOVERNANCE.md` | `bb37e9c5145431e80256d1c17791b2335b7e76a44eaa8474ae88b1d72624aab7` | `complete_source_read` |
| `vision/ADRS-AND-EXTENSION-CHARTER.md` | `1c66726d17c796d758f5efceac8d14dba9bb96090dc7bc72db82d8ab87260286` | `complete_source_read` |
| `papers/COSMO-SMALL-WAM-43-EXPERIMENTS.md` | `b47a094bbfde3957e7966673a496fb78f73bcb6adb207d885f9eb6003da08d60` | `complete_source_read` |
| `platform/backend/app/workers/cosmo_http_worker.py` | `7bbb587ea785d557d6e596a13e856f0c52e4b11c9b9469afa884edbd0553f791` | `complete_source_read` |

The 2,400-step-per-demo and ~100 ms adapter references inherit the scope of the pinned experiment brief; they are not new WorldOS measurements.
