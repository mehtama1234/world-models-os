# Paired policy promotion on physical picking jobs

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

## Question

When should a release lead replace the incumbent? A failed pick that the incumbent completed is a lost capability. A failure shared by both policies counts against the absolute job floor. Count candidate wins, incumbent wins (losses for the candidate), joint successes and joint failures separately. A gain elsewhere cannot cancel a lost capability under this protocol.

## Registration before inspecting the new outcomes

Use RoboArena's February 3, 2026 snapshot at `1e7e7d092bf21eadec5816cc6603476cbe1eee10`. Use physical sessions starting on or after August 6, 2025 UTC, after the prior archive closed. Exclude every session ID in both existing WorldOS extracts. Retain nonempty site and instructions beginning with put, pick, place or move as a whole word. Normalize case and whitespace. Require valid start and completion times. Rank unordered pairs of distinct policy identifiers by the number of qualifying sessions in which each appears exactly once, before reading success values. Choose the most common pair, breaking ties lexically. Call the lexically first identifier incumbent and the second candidate. This assignment defines the replay scenario. The publisher's names do not establish a checkpoint lineage. Keep sessions with two reported binary full-task outcomes. Report omissions. [Pinned dataset](https://huggingface.co/datasets/RoboArena/DataDump_02-03-2026/tree/1e7e7d092bf21eadec5816cc6603476cbe1eee10)

Sort by start and session ID. Use the earliest floor(N/3) matched sessions for calibration. Exclude holdout sessions starting before the last calibration completion. For each policy, freeze a success probability of (successes + 1)/(attempts + 2) within destination families. Classify the instruction by its last occurrence of bowl, drawer, plate, bin, box or cup as a whole word, else other. Use 1/2 for an unseen family. Forecasts guide trial order. Outcomes alone determine promotion.

Within each site, group consecutive holdout sessions into five-pair checklists. Report all incomplete tails and never transfer them across sites. The job floor is three successful candidate tasks out of five. Allow at most one incumbent success paired with candidate failure. A checklist meeting both requirements calls for promotion. Use this same rule for the full-information reference verdict. Report when the paired guard changes a verdict relative to the absolute floor alone.

## Experiment orders and scoring

Give all orders the same budget from zero to five matched physical pairs. Checklist follows session order. Frozen gap chooses the largest absolute difference in forecast probabilities. WorldOS chooses a set of remaining pairs whose outcomes could settle either requirement in the least estimated time. Break equal-cost plans by fewer pairs, then forecast support, then deterministic identifiers. Prefer a hold certificate on a remaining tie. Charge one unit per archived pair and keep unknown hardware hours unknown. Complete a selected pair before revealing another label. An unresolved decision at the cap defaults to hold. Report conclusive decisions, pairs spent, missed holds and unnecessary holds with their denominators, the predeclared loss of 10 per miss and 1 per unnecessary hold, and the four joint-outcome counts. Preserve source paths, source hashes, policy slots, exact forecasts, panel memberships and revealed session IDs.

The target is an auditable comparison on this finite archive. A hypothetical budget counts physical pairs the evaluator would have revealed. Production sampling, measured reset hours, checkpoint hashes and prospective field validation require separate evidence. Publish the results even if the paired guard changes no verdict or the checklist matches or beats WorldOS.

## Field-transfer assessment

Keep the finite checklist verdict separate from deployment support. Define the evaluation archive as all complete holdout panels after the frozen calibration period. Report the number of observations, sites, task families and site/task strata. Report each site share and the effective site count, computed as (1 / sum_s p_s^2). Report descriptive 95% Wilson intervals for candidate success, incumbent-only regression, shared failure and outcome agreement. These intervals describe the registered archive under an iid approximation. They are not production-population confidence claims.

Set the deployment claim to **UNKNOWN** unless the evaluation has a partner production sampling frame, known sampling probabilities or an explicit site mix, at least three observed sites and at least three observed task families. Keep reset and cycle-hour claims unknown when comparable timing is absent. A support-building experiment adds one fresh matched pair in the least-observed site/task stratum. A decision-certifying experiment follows the frozen WorldOS checklist path. The operator records which objective was selected before outcome reveal as an immutable intent receipt. A support experiment can reduce descriptive imbalance. It cannot establish a population rate without the missing sampling frame.

## Source revision correction before scoring

Registration `e1c594b` originally pinned the dataset-card commit `bb28f12fba348f7e9424c0253c331b15c781940b`. The extractor found zero session metadata files there. The pin above identifies the completed upload of the same February snapshot. This correction precedes outcome extraction. All cohort, decision and scoring rules follow the original registration.
