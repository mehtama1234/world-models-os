# WorldOS v4 — Multi-Site Fleet Rollout, Live Canary Shadowing & Continuous Drift Rollback

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

> **Status:** Architecture & Governance Specification (WorldOS v4 + v5 Horizon)
> **Builds Directly On:** WorldOS v1 (`platform/` Products A–D + `/picking`, `/pilot`, `/promotion`), WorldOS v2 (`vision/NORTH-STAR-V2-WORLD-KERNEL.md` — Residuals, Active Acquisition, Signed Passports), and WorldOS v3 (`kernel.py` — 5-Stage Autonomous World Kernel & Cryptographic Chain Verification).
> **Core Thesis:** Passing offline TruthBench and issuing a single Physical Release Passport proves a candidate policy is *eligible to enter a site*—it does not prove that lighting, gripper wear, friction, or task mix across a multi-site physical fleet will stay stationary tomorrow. **WorldOS v4 governs physical deployment as a progressive, zero-trust state machine** that locks uncertified policies in shadow mode, monitors live physics and AA203 shield telemetry at every canary step, rolls back deterministically on drift, and feeds every rollback directly back into `plan_acquisition`.

---

## 1. End-to-End Fleet Governance Architecture

```mermaid
flowchart LR
  subgraph KERNEL["WorldOS v3 Kernel & Evidence Plane"]
    CYCLE["5-Stage Kernel Cycle\n(/api/v1/kernel/cycle)"]
    CHAIN["Chain Verifier\n(chain_valid = True)"]
    PASS["Physical Release Passport\n(status = ISSUED)"]
  end

  subgraph GATE["Zero-Trust Actuator Unlock Gate"]
    ZTG{"chain_valid == True\nAND\nstatus == ISSUED ?"}
  end

  subgraph FLEET["WorldOS v4 Progressive Fleet State Machine"]
    SLOCK["SHADOW_LOCKED\n(Actuators Locked,\nTelemetry Only)"]
    SHAD["SHADOW\n(0% Actuation,\nLive Dream-vs-Real Tap)"]
    C10["CANARY_10\n(10% Site Traffic)"]
    C50["CANARY_50\n(50% Site Traffic)"]
    F100["FLEET_100\n(100% Site Traffic)"]
    HALT["HALTED_ROLLBACK\n(Revert to Incumbent +\nImmutable Receipt)"]
  end

  subgraph WATCHDOG["Physics-Triggered Rollback Watchdog"]
    MON["Live Site Telemetry Window\nlatency_ms > 190\nprimary_fault != nominal\nshield_rate > 0.15\nfailure_rate > 0.20"]
  end

  subgraph LOOP["Self-Healing Active Acquisition Loop"]
    ACQ["plan_acquisition\n(/api/v1/acquisition/plan)\nTarget Regressed Stratum +\nAnti-Leak Lineage Guard"]
  end

  CYCLE --> CHAIN
  CYCLE --> PASS
  CHAIN --> ZTG
  PASS --> ZTG

  ZTG -->|"No (Blocked / Insufficient Support)"| SLOCK
  ZTG -->|"Yes (Cryptographically Verified)"| SHAD

  SHAD -->|"Healthy Shadow Window"| C10
  C10 -->|"Healthy Canary Window"| C50
  C50 -->|"Healthy Canary Window"| F100

  C10 --> MON
  C50 --> MON
  F100 --> MON

  MON -->|"Any Threshold Breached"| HALT
  HALT -->|"Emit Regressed Stratum + Fault Mode"| ACQ
  ACQ -->|"Next Collection Recipe -> Retrain"| CYCLE
```

---

## 2. Progressive Stage State Machine

Every site rollout tracks a candidate policy revision against a pinned incumbent revision inside an immutable, content-addressed SQLite/PostgreSQL record.

| Stage | Actuator Traffic | Entry Precondition | Allowed Transitions | Operational Meaning |
| :--- | :---: | :--- | :--- | :--- |
| `SHADOW_LOCKED` | `0%` | Created when `chain_valid != True` **or** `passport.status != "ISSUED"` | Terminal until a new verified passport/cycle is bound | Candidate may run dry-run dream-vs-real residual logging only; physical actuator unlock is cryptographically forbidden. |
| `SHADOW` | `0%` | `chain_valid == True` **and** `passport.status == "ISSUED"` | `CANARY_10`, `HALTED_ROLLBACK` | Candidate predicts actions in parallel with incumbent on live sensor streams; residuals and latency are audited without moving hardware. |
| `CANARY_10` | `10%` | Healthy `SHADOW` window (zero physics/SLA breaches) | `CANARY_50`, `HALTED_ROLLBACK` | Limited live actuation on a bounded subset of cells/shifts under AA203 control-invariant shield supervision. |
| `CANARY_50` | `50%` | Healthy `CANARY_10` window across target shift/site | `FLEET_100`, `HALTED_ROLLBACK` | Expanded multi-cell rollout testing shift-to-shift lighting, object-mix, and gripper-wear invariance. |
| `FLEET_100` | `100%` | Healthy `CANARY_50` window with bounded failure & shield rates | `HALTED_ROLLBACK` | Full site promotion; continuous drift watchdog remains permanently active. |
| `HALTED_ROLLBACK` | `0%` (Reverted) | Any physics-triggered threshold breach or manual operator emergency halt | Terminal (requires new acquisition + kernel cycle) | Immediate revert to pinned incumbent revision, immutable rollback receipt persisted, and automatic `plan_acquisition` trigger fired. |

**Key State-Machine Invariants:**
- **No Stage Skipping:** Transitions must follow `SHADOW -> CANARY_10 -> CANARY_50 -> FLEET_100`. Direct jumps from `SHADOW` to `FLEET_100` are rejected (`409 Conflict` / `422 Unprocessable Entity`).
- **Fail-Closed Default:** Missing, stale, or NaN telemetry metrics never count as nominal; an unavailable action worker immediately triggers `SAFE_STOP_RECOVERY` and blocks advancement.

---

## 3. Zero-Trust Passport Gate (Actuator Unlock)

Before any site can leave `SHADOW` / `SHADOW_LOCKED` and unlock physical actuators (`CANARY_10`), the fleet controller enforces a strict **two-key zero-trust gate**:

1. **Cryptographic Kernel Chain Integrity (`chain_valid == True`):**
   - Verified via `verify_kernel_chain(conn, cycle_id)` (`POST /api/v1/kernel/verify-chain/{cycle_id}`).
   - Recomputes the SHA-256 chain across all 5 kernel stages (Dream-vs-Real Residual Audit → TruthBench 4-Axis Gate → Lineage Anti-Leak Check → Active Acquisition Plan → Signed Passport). Any tampered or missing artifact immediately sets `chain_valid = False`.
2. **Issued Physical Release Passport (`status == "ISSUED"`):**
   - Verified via `evaluate_passport` (`POST /api/v1/passport/issue`), which requires:
     - `lineage_passed == True` (zero train/val source-episode copy leakage, `exp027` guard),
     - `truthbench_certified == True` and `proxy_inversion_detected == False`,
     - `shield_sla_ok == True` (`<190 ms` p99) and `shield_safe_stop_verified == True`,
     - `physical_certificate_state == "RELEASE"` and `field_frame_registered == True`.
   - If a partner sampling frame is missing, the passport emits `INSUFFICIENT_FIELD_SUPPORT` (preserving `UNKNOWN` rather than fabricating fleet generalization) and the rollout is strictly held in `SHADOW_LOCKED`.

---

## 4. Physics-Triggered Auto-Rollback Thresholds

During `SHADOW`, `CANARY_10`, `CANARY_50`, and `FLEET_100`, every incoming site telemetry window is evaluated deterministically against four hard physical safety limits. **Breaching any single threshold immediately transitions the rollout to `HALTED_ROLLBACK`:**

| Telemetry Metric | Auto-Rollback Threshold | Fundamental Limit Violated | Immediate System Action |
| :--- | :--- | :--- | :--- |
| `latency_ms` | `> 190` ms | `waiting_or_movement` | Violates AA203 real-time closed-loop control SLA; revert to incumbent and latch `SAFE_STOP_RECOVERY` on timeout. |
| `primary_fault` | `!= "nominal"` | `information` / `boundary_constraint` / `feedback_or_delay` | Dream-vs-real residual engine attributed `perception_shift`, `dynamics_shift`, or `horizon_drift`; halt before physical contact failure compounds. |
| `shield_rate` | `> 0.15` (15% of ticks) | `boundary_constraint` | AA203 control-invariant safe-set is overriding the candidate too frequently; policy is relying on the safety net rather than valid dynamics. |
| `failure_rate` | `> 0.20` (20% of trials) | `sample_support` / `incentive_or_proxy_gap` | Physical job/pick failure rate exceeds bounded release tolerance; revert immediately and log regressed stratum. |

Every rollback writes a content-addressed `rollback_receipt` containing the exact triggering metric(s), timestamp, site ID, candidate/incumbent revisions, and SHA-256 digest.

---

## 5. Automatic Feedback Loop into Active Data Acquisition (`plan_acquisition`)

A rollback is not a dead end—it is the highest-signal data request in the fleet. Whenever any site transitions to `HALTED_ROLLBACK`, the fleet controller automatically invokes `plan_acquisition` (`platform/backend/app/engines/acquisition.py`):

1. **Stratum Injection:** The regressed `(site_id, task_family)` stratum is updated with the observed rollback `failure_rate`, `shield_rate`, and `primary_fault` attribution (`perception_shift`, `dynamics_shift`, or `horizon_drift`).
2. **Targeted Recipe Emission:** `plan_acquisition` computes the Wilson uncertainty interval and ranks the regressed site/task at the top of the `AcquisitionRecipe` queue, specifying the exact number of matched incumbent/candidate physical demonstrations required to close the `sample_support` gap.
3. **Anti-Trap Enforcement:** The generated acquisition plan automatically binds:
   - `verify_split_lineage` to block synthetic color-augmentation copy leakage across train/val splits (`exp027/029/032` guard), and
   - Proportional fine-tuning step scaling (`~2,400 steps/demo` rule from `exp037/042`) so newly collected demonstrations are never under-trained.
4. **Closed-Loop Re-Entry:** Once teleoperation completes and the revised checkpoint is trained, it enters a fresh `POST /api/v1/kernel/cycle` run to earn a new verified chain and Physical Release Passport before re-entering `SHADOW`.

---

## 6. Concrete API Contract Table

| Endpoint | Method | Purpose | Key Request Fields | Key Response Fields & Invariants |
| :--- | :---: | :--- | :--- | :--- |
| `/api/v1/fleet/rollouts` | `POST` | Register a new multi-site candidate rollout against a kernel cycle & passport | `site_id`, `task_family`, `candidate_revision`, `incumbent_revision`, `cycle_id`, `passport_id` | `rollout_id`, `stage` (`SHADOW` if `chain_valid && ISSUED`, else `SHADOW_LOCKED`), `gate_summary`, `artifact_sha256` |
| `/api/v1/fleet/rollouts` | `GET` | List active and historical fleet rollouts across sites | `?site_id=`, `?stage=`, `?limit=50` | Array of rollout summaries with current `stage`, `traffic_pct`, `passport_status`, and latest telemetry status |
| `/api/v1/fleet/rollouts/{rollout_id}` | `GET` | Inspect full rollout state, telemetry history, and any rollback/acquisition receipts | Path `rollout_id` | Full rollout record, stage history, `rollback_receipt` (if halted), and linked `acquisition_plan_id` |
| `/api/v1/fleet/rollouts/{rollout_id}/advance` | `POST` | Promote a rollout one step along `SHADOW -> CANARY_10 -> CANARY_50 -> FLEET_100` | `operator_note` (optional), `require_fresh_telemetry` (default `true`) | Updated `stage` and `traffic_pct`; returns `409`/`422` if `SHADOW_LOCKED`, `HALTED_ROLLBACK`, or zero-trust gate fails |
| `/api/v1/fleet/rollouts/{rollout_id}/telemetry` | `POST` | Ingest a live site telemetry window and run the physics rollback watchdog | `latency_ms`, `primary_fault`, `shield_rate`, `failure_rate`, `sample_count`, `window_id` | `decision` (`HEALTHY` or `AUTO_ROLLBACK`), `breached_thresholds[]`, updated `stage`, and auto-generated `acquisition_plan` on rollback |
| `/api/v1/fleet/rollouts/{rollout_id}/rollback` | `POST` | Manually trigger an immediate operator rollback to the pinned incumbent | `reason`, `primary_fault` (optional) | `stage: "HALTED_ROLLBACK"`, `traffic_pct: 0`, `rollback_receipt`, and linked `acquisition_plan` |
| `/api/v1/kernel/verify-chain/{cycle_id}` | `POST` | Upstream zero-trust key #1: verify SHA-256 chain across all 5 kernel stages | Path `cycle_id` | `chain_valid: bool`, per-stage artifact digests |
| `/api/v1/passport/issue` | `POST` | Upstream zero-trust key #2: issue or block a signed Physical Release Passport | Lineage, TruthBench, AA203 shield, and physical certificate inputs | `status` (`ISSUED` \| `BLOCKED` \| `INSUFFICIENT_FIELD_SUPPORT`), `passport_sha256` |
| `/api/v1/acquisition/plan` | `POST` | Downstream self-healing loop: compute prioritized teleop collection recipe | `strata[]`, `shield_interventions`, `fault_mode`, `budget_pairs` | Ranked `AcquisitionRecipe[]`, lineage verification status, proportional step budget |

---

## 7. Long-Term Horizon: WorldOS v5 (Federated Edge-Worker Mesh & Human Meaning-Review Governance)

While WorldOS v4 closes the loop for deterministic multi-site rollout and rollback, **WorldOS v5** scales governance across heterogeneous hardware fleets and human oversight boundaries:

### 7.1 Federated Edge-Worker Mesh
- **Tiered Compute Routing:** A unified `WORLDOS_ADAPTERS` mesh automatically routes sub-`190 ms` closed-loop actuation to local Tier 1 edge WAMs (`CosmoSmallWAM` 52M on RTX 3090/4090 or Jetson Thor), while asynchronously dispatching high-residual episodes to Tier 2 cluster workers (`PointWorld`, `Cosmos-Predict2.5`, `V-JEPA 2-AC`, `Self-Forcing++`) for 3D/4D counterfactual replay.
- **Regional Telemetry Federation:** Sites run autonomous local SQLite/edge watchdogs so a WAN outage never stalls an AA203 shield or auto-rollback, while PostgreSQL + Redis streams replicate content-addressed residual summaries and Wilson field-support counts across sites without raw video exfiltration.
- **Cross-Site Drift Correlation:** Detects whether a rollback is a *local hardware fault* (e.g., single-cell gripper slip at `site_b`) versus a *global policy defect* (correlated `dynamics_shift` across multiple sites), pausing sibling `CANARY_50` rollouts automatically when global drift is confirmed.

### 7.2 Human Meaning-Review Governance
- **Strict Claims Boundary (`claims_allowed: false`):** Every automated kernel cycle, residual fault attribution, findings-ledger entry, and cross-site generalization claim enters the system with `review_status: "draft_awaiting_meaning_review"` and `claims_allowed: false`.
- **Three-State Human Sign-Off (`Accept / Revise / Reject`):** Machines may halt unsafe rollouts autonomously (`HALTED_ROLLBACK`), but promoting a new physical claim or expanding an approved operating envelope across unmeasured deployment frames requires an explicit human Meaning Review signature that inspects:
  1. The plain-language causal mechanism and disproof test (no circular proxy metrics),
  2. Verified SHA-256 source/episode lineage (`verify_split_lineage`), and
  3. Honest preservation of `UNKNOWN` wherever partner sampling frames are incomplete.
- **Immutable Governance Audit Trail:** Every Meaning Review decision, passport issuance, canary promotion, and physics-triggered rollback is chained in an append-only ledger, ensuring every physical robot action on the floor is traceable back to its exact code, data, physics check, and human approval.
