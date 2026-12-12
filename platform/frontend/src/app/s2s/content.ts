/* Generated from the approved prototype content (data.js). Line references checked at commit 86b3172. */
import type { ModelSpec } from "./model";
import type { EvidenceKind } from "./model";

export const MODEL: ModelSpec = {
 "alt": "Isometric scale model of WorldOS as a release bench: session importer, frozen forecast, trial chooser, the picking cell in rust with an arm and a bowl, the release engine, a decision receipt, and a ghost for measured cycle hours.",
 "focus": "cell",
 "focusName": "the picking cell",
 "parts": [
  {
   "id": "hours",
   "kind": "ghost",
   "a": 50.4,
   "b": 36.0,
   "h": 25.2,
   "label": "Measured cycle hours",
   "source": "pilot timing records",
   "z": 0,
   "x": 0.0,
   "y": 0,
   "dy": 0.0
  },
  {
   "id": "receipt",
   "x": 9.0,
   "a": 32.4,
   "b": 27.0,
   "h": 14.4,
   "sz": 3,
   "label": "Decision receipt",
   "note": "sealed with hashes",
   "z": 0,
   "y": 56.4,
   "dy": 9.0
  },
  {
   "id": "release",
   "a": 50.4,
   "b": 36.0,
   "h": 27.0,
   "tx": 3,
   "label": "Release engine",
   "note": "HOLD / RELEASE / PENDING",
   "tone": "esp",
   "slots": 3,
   "z": 0,
   "x": 0.0,
   "y": 101.28,
   "dy": 18.0
  },
  {
   "id": "cell",
   "a": 54.0,
   "b": 50.4,
   "h": 10.8,
   "label": "Picking cell",
   "note": "runs the matched pair",
   "z": 0,
   "x": 0.0,
   "y": 149.88,
   "dy": 27.0
  },
  {
   "id": "arm",
   "x": 7.2,
   "a": 14.4,
   "b": 14.4,
   "h": 36.0,
   "z": 10.8,
   "kind": "cyl",
   "rings": 3,
   "y": 157.08,
   "dy": 27.0
  },
  {
   "id": "bowl",
   "x": 32.4,
   "a": 14.4,
   "b": 14.4,
   "h": 5.4,
   "z": 10.8,
   "kind": "cyl",
   "open": true,
   "y": 155.28,
   "dy": 27.0
  },
  {
   "id": "plate",
   "x": 32.4,
   "a": 16.2,
   "b": 12.6,
   "h": 2.7,
   "z": 10.8,
   "y": 178.68,
   "dy": 27.0
  },
  {
   "id": "chooser",
   "a": 50.4,
   "b": 30.6,
   "h": 21.6,
   "sz": 2,
   "label": "Trial chooser",
   "note": "forecast gap per minute",
   "z": 0,
   "x": 0.0,
   "y": 215.568,
   "dy": 36.0
  },
  {
   "id": "forecast",
   "x": 5.4,
   "a": 39.6,
   "b": 32.4,
   "h": 27.0,
   "sx": 2,
   "label": "Frozen forecast",
   "note": "hashed before any trial",
   "z": 0,
   "y": 264.48,
   "dy": 45.0
  },
  {
   "id": "importer",
   "a": 50.4,
   "b": 37.8,
   "h": 23.4,
   "ty": 4,
   "label": "Session importer",
   "note": "matched hardware pairs",
   "z": 0,
   "x": 0.0,
   "y": 312.384,
   "dy": 54.0
  }
 ],
 "focusGroup": [
  "arm",
  "bowl",
  "plate"
 ]
};

export type Step = { title: string; body: string; src: string; part: string; partName: string };
export const STEPS: Step[] = [
 {
  "title": "Import matched sessions",
  "body": "Archive sessions are filtered to pick-and-place into a bowl, drawer or plate.",
  "src": "platform/backend/scripts/import_roboarena.py:19",
  "part": "importer",
  "partName": "Session importer"
 },
 {
  "title": "Freeze the forecast",
  "body": "Only sessions that ended before the cutoff train it. Each policy gets a success estimate, and the forecast is hashed.",
  "src": "platform/backend/app/engines/picking_replay.py:9 · :21 · :32",
  "part": "forecast",
  "partName": "Frozen forecast"
 },
 {
  "title": "Choose the next trial",
  "body": "Either the largest forecast gap per minute, or the cheapest path that could settle the checklist.",
  "src": "platform/backend/app/engines/picking_replay.py:13 · release.py:7-37",
  "part": "chooser",
  "partName": "Trial chooser"
 },
 {
  "title": "Run the pair in the cell",
  "body": "Both policies run the same job. The measured outcome is recorded against the frozen forecast.",
  "src": "platform/backend/app/routers/picking.py:369",
  "part": "cell",
  "partName": "Picking cell"
 },
 {
  "title": "Decide from finite bounds",
  "body": "HOLD if failures exceed what is allowed; RELEASE only if failures plus unresolved still fit. Otherwise pending.",
  "src": "platform/backend/app/engines/release.py:9-20",
  "part": "release",
  "partName": "Release engine"
 },
 {
  "title": "Seal the decision receipt",
  "body": "The decision is written with its hashes and provenance for audit.",
  "src": "platform/backend/app/routers/picking.py:583",
  "part": "receipt",
  "partName": "Decision receipt"
 }
];

export type Claim = { id: string; claim: string; value: string; kind: EvidenceKind; src: string; quote?: string; note?: string };
export const CLAIMS: Claim[] = [
 {
  "id": "W-01",
  "claim": "Matched hardware sessions in the replay",
  "value": "53",
  "kind": "run",
  "note": "Re-run: python3 -m app.engines.picking_replay (11 + 5 + 7 earlier, 17 + 5 + 8 later).",
  "src": "README.md:5",
  "quote": "…plication study, or define a new matched trial. The same view replays 53 matched hardware sessions with two [archive] policies. [Replay result and reproduction steps](v…"
 },
 {
  "id": "W-02",
  "claim": "Chance a random destination hits the winner",
  "value": "1 in 3",
  "kind": "run",
  "note": "The replay engine reports chance_hit 0.333.",
  "src": "vision/PICKING-REPLAY.md:20",
  "quote": "…*later observed policy success rates**. A uniform random choice had a 1-in-3 chance of hitting this sample's winner. This was one retrospective decision.…"
 },
 {
  "id": "W-03",
  "claim": "WorldOS order: checklists settled at a two-pair cap, and total pairs",
  "value": "4/6 · 14",
  "kind": "run",
  "src": "vision/PICKING-REPLAY.md:53",
  "quote": "| WorldOS | 4/6 | 14 |"
 },
 {
  "id": "W-04",
  "claim": "Frozen-gap order: checklists settled, and total pairs",
  "value": "3/6 · 16",
  "kind": "run",
  "src": "vision/PICKING-REPLAY.md:54",
  "quote": "| Frozen gap | 3/6 | 16 |"
 },
 {
  "id": "W-05",
  "claim": "Forecast cutoff",
  "value": "2025-04-24",
  "kind": "code",
  "src": "platform/backend/app/engines/picking_replay.py:9",
  "quote": "CUTOFF = \"2025-04-24T00:00:00Z\""
 },
 {
  "id": "W-06",
  "claim": "Cost of a missed failure vs an unnecessary hold",
  "value": "10 : 1",
  "kind": "code",
  "src": "platform/backend/app/engines/release_benchmark.py:9",
  "quote": "\"miss_cost\": 10, \"unnecessary_hold_cost\": 1, \"unresolved_action\": \"HOLD\","
 },
 {
  "id": "W-07",
  "claim": "Default physical-hours reduction target",
  "value": "30 %",
  "kind": "code",
  "note": "A target, not a result: the replay says the reduction remains unverified.",
  "src": "platform/backend/app/routers/pilots.py:21",
  "quote": "DEFAULT_HOURS_REDUCTION_TARGET = 0.30"
 },
 {
  "id": "W-08",
  "claim": "Modelled fast decode time (not measured)",
  "value": "182.4 ms",
  "kind": "code",
  "src": "platform/backend/app/engines/adapters.py:85",
  "quote": "\"fast_direct_wam\": 182.4,"
 },
 {
  "id": "W-09",
  "claim": "Runtime latency threshold",
  "value": "190 ms",
  "kind": "code",
  "src": "platform/backend/app/engines/wam_runtime.py:104",
  "quote": "\"sla_ok\": latency < 190 and not fault,"
 },
 {
  "id": "W-10",
  "claim": "Worker requests in flight per process",
  "value": "4",
  "kind": "code",
  "src": "platform/backend/app/routers/workers.py:27",
  "quote": "WORKER_ROUTE_MAX_IN_FLIGHT = 4"
 },
 {
  "id": "W-11",
  "claim": "Sandbox deadline",
  "value": "0.5 s",
  "kind": "code",
  "src": "platform/backend/app/engines/code_sandbox.py:453",
  "quote": "deadline = Timer(0.5, terminate)"
 },
 {
  "id": "W-12",
  "claim": "Paired promotion: matched pairs, and candidate failures",
  "value": "55 · 51",
  "kind": "run",
  "src": "vision/PAIRED-PROMOTION-RESULTS.md:6",
  "quote": "Across 55 matched hardware pairs, the candidate failed 51 tasks. On 47 of those tasks the incumbent al…"
 },
 {
  "id": "W-13",
  "claim": "Effective site count — the doc says 1.47; its own inputs give 1.42",
  "value": "1.47 vs 1.42",
  "quote": "The effective site count is 1.47 because [site] supplies nine of eleven checklists and [site] supplies two.",
  "kind": "conflict",
  "note": "effective_sites = 1 / hhi (platform/backend/app/engines/field_support.py:73). With 9 and 2 of 11 checklists: 1 / ((9/11)² + (2/11)²) = 121/85 = 1.4235. The engine returns 1.4235.",
  "src": "vision/PAIRED-PROMOTION-RESULTS.md:33"
 },
 {
  "id": "W-14",
  "claim": "Papers in the ledger — README says 18; the ledger and catalog hold 20",
  "value": "18 vs 20",
  "kind": "conflict",
  "note": "papers/findings-ledger.json has 20 entries; papers/CATALOG.md:5 also says 20.",
  "src": "README.md:20",
  "quote": "- **[papers/](papers/)** — 18 SHA-256-pinned World Models papers/systems ([`findings-ledger.json`](papers/findings…"
 },
 {
  "id": "W-15",
  "claim": "Labs called “verification kernels” — every lab that runs prints PASS",
  "value": "8 PASS",
  "kind": "conflict",
  "note": "labs/run_all_labs.py:24 prints PASS for any lab that returns; no lab file asserts a result. Running it also rewrites a tracked file, data/exports/lab-verification-results.json.",
  "src": "README.md:21",
  "quote": "- **[labs/](labs/)** — 8 deterministic, pure-Python Zero-GPU verification kernels (`lab01`..`lab08`) verifying the platform's core causal mechanisms."
 },
 {
  "id": "W-16",
  "claim": "Packet tooling named in the agent guide",
  "value": "missing",
  "kind": "conflict",
  "note": "scripts/ holds only verify_audit_chain.py and its test; there is no tools/ directory.",
  "src": "AGENTS.md:35",
  "quote": "python3 scripts/why_ladder.py scaffold \\"
 },
 {
  "id": "W-17",
  "claim": "Physical-hours reduction actually achieved",
  "value": "—",
  "kind": "unknown",
  "note": "Needs pilot timing records.",
  "src": "vision/PICKING-REPLAY.md:94",
  "quote": "…efore testing are missing. The proposed 30% hours reduction therefore remains unverified. Use the [physical release pilot](../platform/README.md#physical-rele…"
 },
 {
  "id": "W-18",
  "claim": "Backend tests in the last full local run",
  "value": "304 · 9 skipped",
  "kind": "doc",
  "note": "Not re-run here: the web framework is not installed.",
  "src": "vision/OVERALL-NORTH-STAR-REVIEW.md:1117",
  "quote": "…overs ready and unavailable states. Full local acceptance passes with 304 backend tests (9 skipped), clean OpenAPI type regeneration, and 46 Playwright cases…"
 },
 {
  "id": "W-19",
  "claim": "Vision gates re-run here: documents checked, source pins verified",
  "value": "15 · 295",
  "src": "python3 vision/verify_claims_gate.py · verify_north_star_sources.py · re-run 2026-12-12",
  "kind": "run",
  "note": "Both exit 0."
 },
 {
  "id": "W-20",
  "claim": "Edge and scripts tests re-run here",
  "value": "25 + 5 passed",
  "src": "python3 -m pytest -q platform/edge scripts · re-run 2026-12-12",
  "kind": "run",
  "note": "deploy/ tests fail here only because ssh-keygen is missing from this machine."
 }
];

/** Documented line for each trial order and cohort in the replay benchmark (cross-check only; values come from the API). */
export const BENCH_DOC: Record<string, string> = {
 "a1": "vision/PICKING-REPLAY.md:53",
 "a2": "vision/PICKING-REPLAY.md:54",
 "a3": "vision/PICKING-REPLAY.md:55",
 "b1": "vision/PICKING-REPLAY.md:82",
 "b2": "vision/PICKING-REPLAY.md:83",
 "b3": "vision/PICKING-REPLAY.md:84"
};
