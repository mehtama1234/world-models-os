# Would WorldOS choose the right picking trial?

WorldOS chose a bowl placement. The largest difference between the two policies in later runs was on plates. The first bowl instruction after the cutoff was “place spoon into the bowl”. Both policies failed it. [Original hardware session](https://huggingface.co/datasets/RoboArena/DataDump_08-05-2025/blob/012901aa47d29f34ccfa8c9472587a97e52a3d62/evaluation_sessions/d8e99781-e40e-44f8-a31e-fcbed325baf0/metadata.yaml)

| Destination | Earlier matched pairs | Frozen success, π0 / π0-FAST | Later π0 successes | Later π0-FAST successes | Observed gap, FAST minus π0 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Bowl | 11 | 15.4% / 30.8% | 4/17 | 3/17 | −5.9 pp |
| Drawer | 5 | 28.6% / 42.9% | 0/5 | 1/5 | +20.0 pp |
| Plate | 7 | 22.2% / 33.3% | 2/8 | 4/8 | +25.0 pp |

## How the choice was scored

The input is the Berkeley site of RoboArena's August 2025 release. Each session supplies a language instruction and an operator's binary full-task success label for each named policy. We used every session matching the importer's instruction filter and containing both `pi0_droid` and `pi0_fast_droid`. These are the publisher's policy identifiers. The metadata does not identify a robot serial number or a weight hash. The 53 pairs represent 106 executed policy attempts. Session membership supplies the match. Resets and objects can vary. [Pinned dataset](https://huggingface.co/datasets/RoboArena/DataDump_08-05-2025/tree/012901aa47d29f34ccfa8c9472587a97e52a3d62)

The cutoff is April 24, 2025 at 00:00 UTC. A session must finish before the cutoff to train the forecast and start at or after it to test the forecast. For each policy and destination, predicted success is (earlier successes + 1) / (earlier pairs + 2). This is a historical frequency estimate with one prior success and one prior failure. The choice uses the picking board's absolute forecast gap per trial minute. We assumed equal cost because reset times are unavailable. Destination order breaks forecast ties. WorldOS would start the bowl pair with `pi0_droid`.

“Right” means selecting a destination tied for the largest absolute difference in **later observed policy success rates**. A uniform random choice had a 1-in-3 chance of hitting this sample's winner. This was one retrospective decision. Plate's two-success margin and the five drawer pairs leave considerable uncertainty about the ranking on a new day. The outcome measures full pick-and-place completion. It cannot isolate grasp failures.

The original RT-1 converged and RT-1 15% example remains an aggregate reference. The SIMPLER release reports physical rates and distributes example simulation evaluation videos. We could not verify complete checkpoint-labelled, per-attempt physical outcomes for that pair. The RoboArena result applies to its own two logged policies. [SIMPLER release](https://github.com/simpler-env/SimplerEnv#compare-your-policy-evaluation-approach-to-simpler)

## Reproduce the decision

Open `/picking`, read `GET /api/v1/picking/replay`, or run the offline replay from `platform/backend`.

```sh
python -m app.engines.picking_replay
```

The response includes all session IDs, policy slots, timestamps, labels and source YAML SHA-256 hashes. The importer reads original Git blobs, including their original line endings. To rebuild the cohort, install PyYAML in the import environment and run from the repository root:

```sh
GIT_LFS_SKIP_SMUDGE=1 git clone --no-checkout https://huggingface.co/datasets/RoboArena/DataDump_08-05-2025 ../arena-metadata
python platform/backend/scripts/import_roboarena.py ../arena-metadata
git diff --exit-code -- platform/backend/app/data/roboarena_berkeley.json
```

Forecast SHA-256 is `bbdb11f262a7eb11c10d2d06c84b6cc16461987822df0c846ccf66b228d20eb0`. Held-out evidence SHA-256 is `298ed2dbd5f0a731f1fa66beac6fd04390979991ebc54b48d569d28409753dc1`. Both use compact, key-sorted JSON. Each run checks the stored forecast against earlier evidence. The regression tests check the held-out evidence digest independently.

Evidence scope is `selected_sections_read` (original session metadata and labels). Review status is `draft_awaiting_meaning_review`; `claims_allowed: false`.


## Can the trial order settle a release decision sooner?

The release benchmark asks how many matched pairs it takes to settle a finite checklist. Each of six chronological checklists contains five of the same 30 later sessions. The candidate may fail one full instruction per checklist. We count the publisher's binary outcome. A checklist requires two observed failures for a conclusive hold, or four observed passes for a conclusive release. Once decisive, sampling stops.

All three strategies have the same cap of zero to five paired sessions. The chronological checklist is a stand-in for an operator checklist. Frozen gap prioritizes the largest absolute difference between the earlier policy forecasts. WorldOS chooses the least estimated time in which either decision could be settled. For equal-cost cases on a hold path it tries the highest predicted failure risk first. On a release path it tries the lowest. This is a best-case decision path, and a different observation changes the remaining plan. With live picking studies, the operator freezes the allowance and costs before measurement. Study receipts retain the exact measured evidence behind each decision.

| Order | Checklists settled at a two-pair cap | Total pairs to settle all six |
| --- | ---: | ---: |
| WorldOS | 4/6 | 14 |
| Frozen gap | 3/6 | 16 |
| Chronological checklist | 4/6 | 14 |

All six complete checklists required a hold. Unresolved cases also defaulted to hold. The resulting zero weighted loss for every strategy at every budget cannot establish discrimination between good and bad releases. The scoring scenario assigns ten units to a missed failure and one to an unnecessary hold. The cap counts paired trials, whose physical durations may differ. Historical operator hours, reset times, and inference spend are unknown. This development cohort had already been inspected. It supports neither a field-rate estimate nor the proposed 30% reduction in physical hours.

Open the release benchmark on `/picking` or read `GET /api/v1/picking/release-benchmark` for every budget, decision history, source session ID, both input digests, and the report digest. For new studies, the live acceptance rule checks an unassisted one-item lift or the study's unassisted pick-success outcome. Capture optional timing and spend for each trial. Missing values produce an unknown total. Saving a decision receipt records the time since freeze, with a permanent link to that snapshot.


### Frozen protocol for the next site-transfer evaluation

Before computing scores at other sites, lock the Berkeley forecast, selectors and acceptance rule above. Use the same source revision, both named policies, the same instruction and label filters, and all non-Berkeley locations. Normalize the two documented Washington spelling variants into University of Washington. Group within site, order by start timestamp then session ID, and cut consecutive nonoverlapping panels of five. Report discarded incomplete tails, site-level and pooled results, including sites with no complete panels. Use budgets zero through five, hold while unresolved, and the same 10:1 loss and one-failure allowance. No site-specific fitting. Report release-worthy and hold-worthy panel counts and errors separately. These are geographically separate historical hardware evaluations; production representativeness and measured operator-hour savings require additional evidence.

### Results at separate sites

The protocol was frozen in commit `7e60dec`. The same two policies contributed 53 eligible matched sessions outside Berkeley. We formed nine checklists from 45 sessions. Eight sessions belonged to incomplete final groups. Five misspellings of Berkeley had no eligible sessions and were excluded from the site inventory.

| Site | Eligible sessions | Complete checklists | Unused sessions |
| --- | ---: | ---: | ---: |
| Stanford | 13 | 2 | 3 |
| University Montreal | 10 | 2 | 0 |
| University of Washington | 2 | 0 | 2 |
| UPenn | 11 | 2 | 1 |
| UT Austin | 2 | 0 | 2 |
| Yonsei | 15 | 3 | 0 |
| Frodobots | 0 | 0 | 0 |

| Order | Decisions settled at two pairs per checklist | Total pairs to settle all nine |
| --- | ---: | ---: |
| WorldOS | 2 | 34 |
| Frozen gap | 1 | 36 |
| Chronological checklist | 1 | 34 |

Every complete checklist required a hold. At a two-pair cap WorldOS proved one more hold than chronological order. Across all nine, the two methods spent the same number of pairs. The fallback to hold means a strategy that tests nothing also has zero weighted loss on this sample. The unnecessary-hold rate has no release-worthy denominator. These counts establish neither physical hours saved nor the failure rate on a partner's production jobs.

Run `python platform/backend/scripts/import_roboarena.py ../arena-metadata --external-sites` to regenerate the source extract. Select an evaluation cohort under `/picking`, or read `GET /api/v1/picking/site-transfer` for session-level provenance, unused IDs, decision traces, and per-site and pooled scores at each budget.

The regenerated external cohort file has SHA-256 `3d241419d55012bda61712d979ad0b5586d6547a63ab1db809cfc4585f801134` with LF line endings. Its 53 session IDs are disjoint from the 53 Berkeley sessions. Source inspection covered the matched session metadata and binary outcome fields at the pinned dataset revision.

Across **all 53 eligible external sessions**, including the eight outside complete checklists, `pi0_fast_droid` failed the full task in 28 attempts (52.8%) and `pi0_droid` in 39 (73.6%). The denominator for each policy is one observed execution in each matched session. These are census rates for the registered archive filter. The source supplies neither production sampling probabilities nor a partner workload mix. A release lead can reproduce both counts by summing each policy’s zero-valued success labels in the site-transfer response. [Pinned source metadata](https://huggingface.co/datasets/RoboArena/DataDump_08-05-2025/tree/012901aa47d29f34ccfa8c9472587a97e52a3d62/evaluation_sessions)

Across Berkeley and the external sites, WorldOS and the chronological checklist each used 48 pairs to settle 15 hold decisions. The frozen-gap baseline used 52. Comparable cycle-plus-reset hours and a miss tolerance agreed before testing are missing. The proposed 30% hours reduction therefore remains unverified. Use the [physical release pilot](../platform/README.md#physical-release-pilot) to collect the missing measurements and independently audit the decisions.

## Replay a physical failure through the four products

Open TruthBench and select a failed candidate trial. The default list contains only paired hardware sessions actually revealed by the WorldOS order in the Berkeley release benchmark. For operator studies, follow the TruthBench link on a saved decision receipt. The case list reads the receipt's observation IDs so a later measurement cannot enter an earlier decision.

Product D carries the frozen forecast, both policy observations, release rule, setup, and source verdict into the case. Product A runs a seeded reference approach under simulated camera and friction stress. Product B tests a reference action and its shield in that simulated state. Product C tests both motion transitions and separately evaluates the job rule on the original candidate measurement and a synthetic passing control. The archival rule uses full-task success. The live one-item rule also checks operator intervention. Motion parameters are assumptions. A physically repaired pick requires another frozen hardware study.

Use `GET /api/v1/truthbench/picking-cases`, then `POST /api/v1/flywheel/picking/{trial}`. Both accept an optional `receipt` query parameter. `GET /api/v1/flywheel/picking/chains/{chain_id}` returns the immutable result. Child IDs identify the simulation, shadow tick, sandbox models, and regression runs. The chain and its children commit together. Replaying the same evidence returns the same chain.
