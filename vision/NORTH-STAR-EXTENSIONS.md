# From a failed case to a lasting check

review_status: "draft_awaiting_meaning_review"  
claims_allowed: false

## Why keep the failed turn?

Everyday words are turn, wall, brake, replay, and check. A cart turns toward a wall. Its camera picture looks fine. Replay that turn, try the brake, then keep the check that caught it. Change this answer if braking still crosses the wall.

A warehouse trainer can save one difficult turn for every new driver. The analogy leaves out tire slip and delayed sensors. Transfer the idea to a billing change. A strong answer replays the transfer and checks both balances at every step. A partial answer checks the final sum. A misconception treats a plausible receipt as evidence of conservation.

## One case across four products

The design change is to carry a specific failing observation and its threshold through all four engines. This preserves the cause of the test and makes missed boundary crossings visible. The fundamental limits are sample support and the gap between a proxy and the intended outcome.

1. D records the canonical action, adapter revision, observed value, case identity and passing threshold. A failed axis is selectable independently of the visual ranking.
2. POST `/api/v1/flywheel/remediate` with `run_id`, `adapter` and `axis`. Resolve the evidence server-side. A passing case is ineligible. Map its deficit to a seeded camera perturbation and a near-wall approach. Keep the original run immutable.
3. A replays a turn with persistent anchors and a drifting image track. It converts endpoint reprojection error to a clearance allowance using the mean scene depth and focal length. It returns the stress state, gain, reduced bound, frames and seed. B evaluates the proposed action in that same state and records both the unshielded and applied stopping margins.
4. C replays the two transitions against the same executable stopping-margin invariant. A successful regression distinguishes the unsafe proposal from its feasible replacement. A failed repair remains a failed result. Persist each link and publish the chain atomically. Replay of identical evidence returns the same chain.
5. A case-level repair supports a narrower claim than model-wide certification. Re-certification requires a fresh D run over held-out cases after the adapter changes. Track distinct failures covered and recurrence on held-out seeds. Disprove the proposed benefit if the shield passes by stopping every nominal rollout.

## Adapter boundary

`BaseWorldModelAdapter` advertises a stable name, immutable revision and operation set. `invoke(operation, payload)` accepts versioned JSON. A rollout consumes a seed, world geometry and perturbation. An action consumes state and target and returns a proposed scalar control. A probe translates a canonical command into a native input and returns observations scored by D. Product B retains final authority over the action.

The proposed future trusted-deployment design registers remote workers by name and capability. This is not the current HTTP-worker contract: remote workers and the standalone `/invoke` endpoint currently accept only non-actuating `probe` and `rollout`; remote `action` requests are rejected, while local action inference remains available. Cosmos-Predict2.5 and PointWorld could implement rollout, V-JEPA 2-AC could implement latent planning through action or probe, and Fast-WAM and OpenVLA could implement action only after a separate safety design and target-deployment evidence. The HTTP bridge sends a versioned envelope. Workers normalize meter, pixel and timing units before returning. Reject unsupported operations, stale revisions, invalid shapes and unbounded waits. Track model revision with every result. Reproduce deterministic fixtures locally before accepting a worker.

## Control clock and fallback

Use lab 04 for online gain adaptation, lab 07 for the two-branch likelihood, and the AA203 braking margin for the independent guard. The immediate check takes priority over a delayed verifier. Proposed thresholds below are local policy assumptions.

| State | Enter when | Action and release |
|---|---|---|
| NOMINAL_FAST_WAM | Healthy session with a feasible proposal | Apply the clamped action and adapt gain from the observed residual. |
| ASYNC_OOD_WARNING | First low-density sample, or modeled decode reaches 190 ms | Brake conservatively while the next sample arrives. |
| AA203_INVARIANT_OVERRIDE | Predicted stopping margin is negative or warning repeats | Apply maximum braking opposite velocity. Inspect the applied margin too. |
| SAFE_STOP_RECOVERY | Heartbeat exceeds 250 ms, applied margin is negative, or override was active | Brake to rest. Release after three consecutive healthy samples inside the buffer. |

A state already outside the feasible set may be unrecoverable. Report the residual violation. For a real robot, replace the toy plant with a validated braking envelope including sensing delay, actuator lag and minimum available traction.

## Compute budget per 1,000 rollouts

Define one comparable unit as one model decision or generated clip of a declared shape. Keep decision count, candidate count and horizon explicit when comparing a full task. A long video and a single action deliver different outputs.

Use `step_ms = max(compute_ms, memory_mb / bandwidth_mb_per_ms)`, then `service_ms = overhead_ms + evaluations × step_ms`. Estimated cost is `1000 × service_ms × price_per_gpu_hour / (3600000 × utilization × batch)`. Queue delay adds to response latency. It does not consume GPU time in this estimate. Peak KV memory limits feasible batch size. CPU fixtures incur zero GPU spend.

| Method | Sequential work | What to measure on the target device |
|---|---|---|
| Video diffusion | 50 denoising evaluations | Latency, activation traffic and clip resolution |
| Flow Map | 2 distilled evaluations | Per-evaluation cost and held-out trajectory error |
| Fast-WAM | 1 direct action decode | Control deadline misses and fallback frequency |
| JEPA | Candidate trajectories over a latent horizon | Latent evaluations, candidate batching and task success |

The calculator's editable hourly price and utilization are scenarios. Its per-method compute and traffic inputs are illustrative. The 50-to-2 evaluation ratio alone cannot establish a 25-fold serving speedup. Disprove the estimate by measuring sustained throughput, peak memory and p99 end-to-end timing on equal workloads.

## Evidence boundary

The following manifest pins repository sources at their committed LF content. Inspection scope is `complete_source_read` for the listed documents, ledger, catalog and eight labs. Source spans are the charter's four extension items, the fixtures' four product objects, the cross-repo mechanisms and each lab's simulate function. The ledger carries its own draft gate. Local equations and synthetic scores support deterministic replay only.

- `labs/lab01_latent_jepa.py` · `22dfd1f38c7d4e1aa912948e48605fe650c86d0c19b886e17aa4f541a0a3f3c7`
- `labs/lab02_video_self_forcing.py` · `c11600884c6d479c70d55a3de21c0e01c27f3967fae4ab016f370d4c03822f22`
- `labs/lab03_spatial_3d_loop_closure.py` · `ea2e7f9e7eb41e19b48bfa9f27ca2f66d22a0678589c9c842ed2e0835e5b4590`
- `labs/lab04_wam_latency_sim2real.py` · `812174b7acd9abc0d49787edfcc7b749564ead556072bf5dc7e9339ddf7cdc92`
- `labs/lab05_kalman_belief_filter.py` · `1a4fe8d759bb3ad6aa1b5efdf4f4adb26593ecedd28755965b8705197a44e116`
- `labs/lab06_horizon_myopia_dreamer.py` · `f6c567cd84c99f1dc8aa9b633e0d5ae324b0d9ab6b40bde09b1b1a05c3c930cf`
- `labs/lab07_normalizing_flow_ood_likelihood.py` · `9303ba99217d95db1ea6fc3ad483842fe343b7290add1823f4600d63b7816abe`
- `labs/lab08_visual_proxy_vs_physics_eval.py` · `66eee1c44f23be396b231a3122cdfcea574eea7f52736b0ff9e85b374f179455`
- `papers/CATALOG.md` · `eb8bdefc3d766a10fe6b1f94d2b632b1b77f90a6f89c6e0e6fd9b084a54b4ca8`
- `papers/findings-ledger.json` · `9c9f85f0f7d8081779133631af2e12b40dbc1bb3eef9ef63d62243105bef0de6`
- `vision/ADRS-AND-EXTENSION-CHARTER.md` · `1c66726d17c796d758f5efceac8d14dba9bb96090dc7bc72db82d8ab87260286`
- `vision/CODEX-HANDOFF-SPEC.md` · `e0ff5c178e5bb32eed99b59aff467d23f8abf05785de10c65a162440c0b2f968`
- `vision/CROSS-REPO-MECHANISMS.md` · `41ef8487383799b2d98486b25e62143d9ecbb8337a76a95f0d473a981dfa9871`
- `vision/NORTH-STAR-VISION.md` · `2fde0e6c310164f736a5617616b40efa57811bd6dcf7b3d25ad3c3d832ceffaa`
- `vision/PRODUCTS-A-B-C-D-SPECS.md` · `c51c33801f1ca361e41d9130fbf6b0ad32e7f4be1f52f30f1685a3a51d1d7b27`
- `vision/SYSTEM-DESIGN-ARCHITECTURE.md` · `50bd808e90e2fdd4d5fc76aab6b2c20a6561c14bfe4dc4981dc2b87b824ce945`
- `vision/contracts/api-fixtures.json` · `11bfc8e4c22a1111d3b6cea54f54d1e7c4eac3abc0fdc3c718e9287505165f6c`
