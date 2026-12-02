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
