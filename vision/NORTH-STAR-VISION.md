# WorldOS North Star

Help a robotics team decide whether a new policy is ready for a specific job, and identify the smallest physical experiment that could change that decision.

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

## The release decision

A release lead has one picking cell, two policy revisions and a limited shift to compare them. A faster cycle can conceal a double-pick. The operator needs a reproducible setup, the evaluator needs a prediction made before seeing the outcome, and the lead needs to know where the evidence runs out.

SIMPLER compared simulated and physical manipulation performance. The Veo robotics evaluation paired simulation with over 1,600 real evaluations spanning eight checkpoints and five tasks. These are reasons to use capable simulators as inputs. Each deployment still needs evidence for its own objects, gripper, conditions and failure definition. [SIMPLER](https://simpler-env.github.io/) · [Veo robotics](https://veo-robotics.github.io/)

## The first slice

Freeze two named policy revisions against the same reset instructions and object conditions. Record each forecast's source and probability of lifting multiple items. Choose a physical trial, bind its measured item count, cycle time and intervention flag to the exact prediction, and keep the original forecast intact. A second run on the other policy completes the matched comparison. State what changed when a new gripper, policy or setup requires a new study.

D owns the release question. A proposes variations. C preserves the executable failure rule. B can propose interventions in shadow mode. A repeated simulation and a physical measurement earn different evidence labels. The original cross-product architecture and deterministic examples remain engineering foundations. [Architecture](SYSTEM-DESIGN-ARCHITECTURE.md) · [Cross-product design](NORTH-STAR-EXTENSIONS.md)

## How the platform earns the next investment

Compare WorldOS, the team's checklist and a simple replay baseline at equal physical-test budgets. Predeclare the cost of a missed regression and of an unnecessary hold. Reserve independently sampled production trials for estimating field rates. Target a 30% reduction in physical-test hours at the partner's agreed miss tolerance. This is a proposed pilot target. The initial targeted pairs can identify disagreements and guide follow-up. Release confidence needs independent repetitions across representative conditions.

Measure reset time, operator time and delay to a release decision alongside inference spend. If ordinary replay selects equally informative trials, use it. If reliable observations are the limiting input, invest in measurement first. The enduring asset is a history of what each model predicted, what physically happened, and which experiment resolved the disagreement.

The public RoboArena evaluation produced 15 complete five-pair job checklists across the Berkeley holdout and separate-site cohort. All 15 called for a hold. WorldOS and chronological order each needed 48 matched pairs to settle them. The archive leaves physical-hour savings and the rate of unnecessary holds unknown. The prospective pilot at `/pilot` lets a partner freeze the budget and miss tolerance, measure each comparison arm, and audit its decisions on separately drawn production picks. [Replay evidence and denominators](PICKING-REPLAY.md) · [Pilot procedure](../platform/README.md#physical-release-pilot)

## When a candidate loses a capability

The paired promotion workflow asks which tasks would lose an existing capability if the candidate replaced the incumbent. Freeze the minimum number of successful tasks and the maximum number of incumbent-only successes before testing. WorldOS reports gains, losses and shared outcomes, then recommends the cheapest matched experiment that could settle either criterion. The February hardware replay distinguished four incumbent-only successes from 47 shared failures across 55 evaluation pairs. [Paired promotion evidence](PAIRED-PROMOTION-RESULTS.md)

## First physical reference

Our first reference cell is the published SIMPLER Google Robot setup. Table IV reports pick-success rates for RT-1 (Converged) and RT-1 (15%) under three can orientations. The standing-can simulation predicts a 23-point advantage for the converged checkpoint. The observed hardware rates favor the 15% checkpoint by eight points. Replicate that condition first, with the same reset and success rubric for each policy. The six historical pairs are aggregates. New run-level measurements require a separately frozen study. [SIMPLER, Table IV](https://simpler-env.github.io/simpler.pdf#page=19)

Evidence scope is `selected_sections_read` for Table IV. PDF SHA-256 is `7414c22de180c5c0a16a48f76e2b4b36d0c6377b4a7e5cccf3f2f3d9e9aa7c8b`. The replication priority is our inference from the published rates.
