# Cross-Repo First-Principles Mechanisms (Self-Contained Reference for Codex)

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

> **Purpose:** This file makes `upenn-cis6280-world-models-concepts-research` **100% self-contained** when Codex runs without sibling repositories mounted. Every mechanism and number below comes from verified Zero-GPU labs across our sibling course repos.

---

## 1. Stanford AA203 — Optimal & Safe Control (Used in Product B & Product A)
- **Control-Invariant Safe Set & Recursive Feasibility (`AA203 Lab 02`):**
  - 1D double integrator $p_{k+1} = p_k + v_k, \; v_{k+1} = v_k + u_k$ with $|p| \le p_{\max}$ (`4.0`) and $|u| \le u_{\max}$ (`0.5`).
  - A state $(p, v)$ is **recursively feasible** only if its braking stopping distance stays inside the wall:
    $$p + \text{sign}(v)\frac{v^2}{2 u_{\max}} \in [-p_{\max}, p_{\max}]$$
  - **Exact Shield Rule for `wam_runtime.py`:** Before applying any WAM action $u_{\text{wam}}$, predict $(p_{\text{next}}, v_{\text{next}})$; if its stopping distance exceeds $p_{\max}$, override with maximal braking $u_{\text{safe}} = -\text{sign}(v)\,u_{\max}$ and set `shield_intervened = true`.
- **Backward Reachable Tube vs. Set (`AA203 Lab 03`):**
  - Score a path by $\min_{\tau \in [0, T]} h(x(\tau))$ (worst safety margin along the *entire* path), never just the endpoint $h(x(T))$.
- **DAgger Covariate-Shift Recovery (`AA203 Lab 04`):**
  - Online residual dynamics adaptation closes friction/gain mismatch (`0.45×` gain shift in CIS 6280 Lab 04: Nominal cost `0.1452`, Delayed `810ms` WAM cost `2.0620`, Fast `190ms` Online-Adapted WAM cost `0.0162`).

## 2. AMMI Geometric Deep Learning — SE(3) Equivariance (Used in Product A & Product D)
- **SE(3) Frame Consistency (`AMMI Lab 04 & Lab 08`):**
  - Rotating and translating a 3D scene by rigid transform $(R, t) \in \text{SE}(3)$ must commute with 3D point-world projection and attention weights (`equivariance_error <= 1e-12` in float64).
  - **Use in `counterfactual_3d.py` & `truthbench_runner.py`:** Verify that rotating camera + 3D persistent point cloud by 360° yields `< 2.0 px` loop-closure error (`1.02 px` in CIS 6280 Lab 03) vs. `> 10 px` (`11.21 px`) for unanchored 2D frame rollouts.

## 3. RL First Principles — Reward-Hacking & KL Anchoring (Used in Product B & Product D)
- **Zero-KL Proxy Over-Optimization (`RL Lab 04 & Lab 08`):**
  - Unanchored optimization (`beta = 0`) drives proxy verifier scores to `95%` while true held-out task quality collapses (`58.1% -> 15.9%`).
  - **Use in `truthbench_runner.py`:** Track both `proxy_score` (visual aesthetics / lenient verifier) and `true_utility` (closed-loop success) side-by-side and explicitly compute `proxy_inversion_gap = proxy_score - true_utility`.

## 4. Stanford CS329A — Step-Level Process Supervision & Tool Backtracking (Used in Product C & Product D)
- **Outcome vs. Process Supervision (`CS329A Lab 02`):**
  - Lenient outcome-only scoring accepts `66.7%` shortcut/lucky reasoning paths, whereas step-level invariant checking catches every intermediate violation (`0%` selection gap).
  - **Use in `code_sandbox.py`:** Check invariants at **every single step** $t = 1 \dots H$ of an agent's dry-run plan — never only on the final state.

## 5. Stanford CS336 — Memory Hierarchy & KV-Cache Budgets (Used in Platform Runtime Telemetry)
- **IO-Aware Serving & Latency Budgets (`CS336`):**
  - Expose explicit `kv_cache_mb`, `nfe_steps` (50-step ODE vs. 2-step Flow Map), and `p99_latency_ms` (`190 ms` Fast-WAM target vs. `810 ms` synchronous imagine-then-act) in telemetry schemas so compute economics are visible alongside accuracy.
