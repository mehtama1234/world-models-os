# Consented, representative physical evidence protocol

This protocol prepares a partner team to collect physical task outcomes that can support a bounded WorldOS decision. It is not a study approval, consent instrument, storage service, data-verification implementation, or evidence that any field trial has run. Do not upload raw media or personal data to the WorldOS API: `/api/v1/episodes` accepts metadata and opaque references only.

## Entry conditions

The partner's authorized research, privacy, safety, and site owners must approve the protocol before collection. Record these in the partner's governed system:

- Exact decision question, target task family, policy revisions, hardware/setup, comparator, and deployment/site scope.
- Named site owners and operators, independent safety-stop authority, incident contact, approved maintenance window, and study oversight/consent determination for each site and jurisdiction.
- Inclusion/exclusion rules and a sampling frame that covers the intended deployment population, including relevant sites, tasks, shifts, operators, and environmental conditions. Explain known frame gaps and selection bias. A convenience sample cannot support broader population claims.
- Predeclared outcomes, failure taxonomy, safety interventions, missing-data rules, analysis plan, stopping rules, sample-size rationale, and any stratified or paired comparison. Freeze them before looking at outcomes.
- Approved media/data location, access boundary, encryption, data minimization, retention/deletion schedule, incident response, and a separate policy for sensitive footage. Consent, privacy approval, and retention enforcement must be verified by their responsible owners; an operator-entered reference is not proof.
- A plan for verifying source bytes and binding each episode to site, task, physical run, policy revision, setup, sampling frame, and timestamp. Record who computes and independently checks hashes.

If any approval, safety owner, defensible sampling frame, protected evidence store, or required source-verification method is absent, set the study to `NOT_RUN`. Do not substitute public replay, simulation, one-site data, or metadata-only manifests.

## Freeze and collect

1. Assign a study ID and freeze the protocol, decision thresholds, policy/checkpoint digests, setup, sampling frame, and analysis code/version. Store immutable copies and hashes in the partner's governed system.
2. Before each trial, verify the site/task stratum, operator authorization, consent state, safety controls, incumbent/candidate identity, setup calibration, and recording path. Stop if the independent safety authority or any required control is unavailable.
3. Randomize or counterbalance candidate/comparator order when appropriate to the study design. Capture predictions and expected outcomes before revealing physical outcomes. Preserve all assigned trials, including failures, aborts, missing outcomes, and operator interventions; do not silently drop inconvenient records.
4. Store raw evidence only in the approved partner-controlled location. Verify each source object's bytes, compute SHA-256 from the stored bytes, and retain the immutable object version, access/consent reference, verifier identity, and verification time. Never infer byte verification from an operator-entered hash.
5. Create a metadata-only WorldOS episode manifest using opaque references, then bind its ID to the matching paired-trial or pilot observation. The WorldOS manifest reports source hash, consent, privacy, and retention as unverified; keep that status until the owning systems provide separate evidence.
6. At each site, reconcile assigned, completed, aborted, failed, missing, and excluded trials against the frozen frame. Explain every deviation and intervention. Verify that no candidate or outcome was relabeled after collection.

## Analyze and decide

Analyze the frozen primary outcome and failure rules exactly as preregistered. Report the denominator, missingness, exclusions, uncertainty, site/task/shift strata, and all safety interventions. Keep site-specific results visible; pooling must not hide a failing stratum or frame coverage gap. Separate measured outcomes from operator reports, model predictions, replay, and simulation.

An evidence result applies only to the recorded revisions, hardware, setup, sites, strata, protocol, and time window. Generalization beyond them requires a justified frame and analysis. A successful finite trial does not establish fleet-wide safety or a population success rate without adequate representative coverage. A WorldOS manifest or receipt does not certify consent, privacy, source bytes, retention, or study approval.

## Acceptance record

Store this record and references to raw protected evidence in the partner's governed system. Do not put credentials, personal data, or media locations in WorldOS manifests or source control. `PASS` requires the frozen criterion and evidence for every required field; `NOT_RUN`, missing, and inconclusive remain non-passing.

| Field | Initial state |
| --- | --- |
| Study ID, protocol version/hash, decision question, and UTC window | `NOT_RUN` |
| Study oversight, consent, privacy, safety, and site approval references | `NOT_RUN` |
| Sites, task strata, hardware/setup, policy/checkpoint digests | `NOT_RUN` |
| Sampling frame, inclusion/exclusion rules, known coverage gaps | `NOT_RUN` |
| Frozen outcomes, failure rules, sample-size rationale, and analysis version | `NOT_RUN` |
| Trial assignment, prediction-before-outcome records, and comparator order | `NOT_RUN` |
| Episode manifest IDs and matching physical run/site/task/revision bindings | `NOT_RUN` |
| Source-byte verification receipts, immutable object versions, and verifier | `NOT_RUN` |
| Consent/privacy/retention enforcement evidence from owning systems | `NOT_RUN` |
| Counts for assigned, completed, failed, aborted, missing, and excluded trials | `NOT_RUN` |
| Per-site/stratum outcomes, uncertainty, safety interventions, and deviations | `NOT_RUN` |
| Independent reviewer, bounded conclusion, and follow-up owner | `NOT_RUN` |

No physical field evidence is established by this protocol or its empty template. Claims remain `draft_awaiting_meaning_review` with `claims_allowed=false` until qualified human Meaning Review is completed in the governed source. Never describe synthetic, public replay, single-host, one-site, or otherwise unrepresentative evidence as multi-site field validation.
