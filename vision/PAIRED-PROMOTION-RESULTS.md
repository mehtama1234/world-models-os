# What failed after switching policies?

review_status: "draft_awaiting_meaning_review"
claims_allowed: false

Across 55 matched hardware pairs, the candidate failed 51 tasks. On 47 of those tasks the incumbent also failed. On four, the incumbent completed the task. A release lead investigating lost capabilities can inspect those four physical comparisons separately from the shared failures.

| Incumbent outcome | Candidate completed | Candidate failed |
| --- | ---: | ---: |
| Completed | 2 | 4 |
| Failed | 2 | 47 |

## Who and what was compared

The most frequent eligible pair in the pinned February 2026 RoboArena release was `paligemma_fast_specialist_droid` and `pi0_droid`. The registered lexical ordering assigned them incumbent and candidate respectively. Those roles describe the comparison. The archive provides publisher policy identifiers and operator-scored full-task completion. It does not establish weight ancestry, identical resets, causal degradation or production prevalence. [Registered protocol](PAIRED-PROMOTION-PROTOCOL.md)

The importer scanned all 3,284 session metadata files. It excluded 106 previously used sessions, 696 earlier sessions, 1,398 outside the task or site criteria and 993 with other policy pairs. The earliest 30 of the 91 matches supplied the frozen probabilities. Of the remaining 61, none overlapped calibration time. Six belonged to incomplete site checklists. Frodobots supplied nine complete checklists and UT Austin supplied two. Each checklist contained five matched sessions.

## What WorldOS would have decided

Every complete checklist called for a hold under the candidate job floor. Adding the limit of one incumbent-only success changed zero final verdicts. At a cap of three pairs per checklist, WorldOS proved ten holds. Each baseline proved nine. The unresolved jobs also defaulted to hold.

| Trial order | Pairs to settle all 11 checklists | Conclusive at a cap of two pairs | Conclusive at a cap of three pairs |
| --- | ---: | ---: | ---: |
| WorldOS | 34 | 0 | 10 |
| Chronological checklist | 35 | 0 | 9 |
| Frozen forecast gap | 35 | 0 | 9 |

There were zero missed holds out of 11 hold-worthy jobs. There were zero release-worthy jobs, so the unnecessary-hold rate is unknown. The same finite-checklist bounds determine each order’s verdict. The observed difference measures the order in which evidence settled the question. Reset time, physical hours saved and an independent field failure rate remain unknown.

## Decision certainty versus field support

The complete checklists contain 55 evaluation observations across two sites. The effective site count is 1.47 because Frodobots supplies nine of eleven checklists and UT Austin supplies two. Descriptive Wilson intervals for the registered archive are shown in the promotion view. They are useful for showing the width of the evidence record. They do not estimate a partner production population.

The support report marks the deployment claim unknown for three reasons. There is no partner production sampling frame. Sampling probabilities and the deployment site mix are absent. The public metadata does not contain comparable cycle and reset hours. The next-experiment selector therefore exposes a decision-certifying pair and a support-building pair as different objectives. The operator must choose the objective before the outcome is revealed.

With hindsight, 32 pairs could have settled all 11 checklists. The first trial WorldOS selected belonged to at least one fastest proof in 10 of 11 checklists, as did the frozen-gap selector’s first trial. Chronological order did so in nine. Several first choices can qualify. For the first Frodobots checklist, WorldOS chose the book move and rotation. Both policies failed it. Four of the five tasks could start a fastest proof there, and WorldOS reached hold after three pairs. [Physical session](https://huggingface.co/datasets/RoboArena/DataDump_02-03-2026/blob/1e7e7d092bf21eadec5816cc6603476cbe1eee10/evaluation_sessions/4ae7b456-b09b-443e-9ede-b8598d5746dd/metadata.yaml)

## Inspect and reproduce

Open `/promotion` or request `GET /api/v1/picking/promotion-replay`. Set a common budget, select a checklist, and inspect the recorded instruction the selector would test next. Reveal its reference verdict to see both policies’ measured outcomes next to their frozen probabilities. A secondary hindsight calculation enumerates every subset of the five measured pairs. It reports all first choices that could start a shortest actual proof. The selectors never read that calculation.

Source inspection covered the session metadata and binary scores. Videos and sensor trajectories were outside the inspection scope (`selected_sections_read`). Each row identifies the original metadata blob by SHA-256 and records its policy slots and timestamps. The generated LF extract has SHA-256 `df68aae051e48810c59b4d1fc62c82ccb7ed373567111c2c31328079f8b4b9e5`. The frozen forecast has SHA-256 `95d09584b01f70992a703aecbb0438bb7cad1c823d76a152fbe0e3a534f9af1f`. [Pinned source](https://huggingface.co/datasets/RoboArena/DataDump_02-03-2026/tree/1e7e7d092bf21eadec5816cc6603476cbe1eee10) · [Registration before extraction](https://github.com/mehtama1234/world-models-os/commit/f0260876e94df50513692d4ce6af175bf0b075df)

With Git and PyYAML available, regenerate the extract from the repository root. Only metadata Git blobs are required.

```sh
GIT_LFS_SKIP_SMUDGE=1 git clone --no-checkout https://huggingface.co/datasets/RoboArena/DataDump_02-03-2026 ../arena-feb-metadata
python platform/backend/scripts/import_promotion.py ../arena-feb-metadata
git diff --exit-code -- platform/backend/app/data/roboarena_promotion.json
```
