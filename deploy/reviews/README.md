# Governed Meaning Review procedure

This procedure defines how a qualified human review is recorded. The API's append-only receipt proves only that a request with a configured reviewer credential was submitted and bound to the exact content hash. It does not prove the person's qualifications, independence, organizational identity, or authority to publish a claim. Those controls remain deployment-owned.

## Before review

1. Name a review owner and identify the qualification policy for the intended reviewer. Record the policy reference and the evidence that the reviewer meets it in the deployment's governed system; do not treat possession of a static API token as qualification.
2. Confirm the reviewer is independent of the claim author and disclose any conflict under the deployment's review policy. Record the conflict check without copying personal or customer data into WorldOS.
3. Identify the exact target (`finding`, `vision`, or `passport`) and compute the content hash from the current governed source. For vision documents, the target ID is the repository path such as `vision/OVERALL-NORTH-STAR-REVIEW.md`. Review the exact text represented by that hash.
4. Give the reviewer the source references and scope limits needed to assess the wording, including whether evidence is synthetic, replayed, single-host, or physically representative. Missing or unrepresentative evidence must remain explicit.

## Record the decision

Submit `Accept`, `Revise`, or `Reject` through `POST /api/v1/reviews` with the exact content hash, reviewer identity, and concise rationale. In production, configure the deployment's OIDC provider using `WORLDOS_REVIEWER_OIDC_ISSUER`, `WORLDOS_REVIEWER_OIDC_INTROSPECTION_URL` (HTTPS), `WORLDOS_REVIEWER_OIDC_CLIENT_ID`, `WORLDOS_REVIEWER_OIDC_AUDIENCE`, and a mounted `WORLDOS_REVIEWER_OIDC_CLIENT_SECRET_FILE`. The optional role settings default to claim `roles` containing `worldos-meaning-reviewer`. The API introspects the presented provider access token and checks `active`, exact issuer and subject, audience, expiry, and required role. Send that token in `X-WorldOS-Reviewer-Token: Bearer …`; it is not stored in the receipt. Configure the provider to expose these claims from its authenticated RFC 7662 introspection endpoint. Production does not accept the development static-token registry.

Also supply the qualification policy reference and SHA-256, eligibility evidence reference and SHA-256, conflict-check reference and SHA-256, and `conflict_status: "clear"`. The API requires these pins in production and includes them in the append-only receipt. It labels them `OPERATOR_SUPPLIED_UNVERIFIED`; provider role membership does not prove qualifications or independence, and WorldOS does not fetch the governed evidence. A missing, unknown, or conflicting status is rejected. Record the returned review ID, receipt hash, timestamp, target, content hash, decision, and rationale in the deployment's governed record. Verify the append-only chain with `GET /api/v1/reviews/verify-chain` and preserve its result alongside the receipt.

- `Accept` means the reviewer accepts the exact wording and its scope. It does not certify technical safety, issue a passport, or prove field performance.
- `Revise` means the wording needs changes. Revise the governed source, calculate its new hash, and request a new review; never reuse the old receipt for changed text.
- `Reject` means the reviewed wording is not accepted. Keep the claim draft-only and record any follow-up owner.

The API receipt is an audit artifact only. It does not modify `papers/findings-ledger.json`, any vision document, release readiness, or a passport. A review is not complete for claims governance until an authorized maintainer records the qualified human's decision against the matching content hash in the governed source. Keep `review_status` at `draft_awaiting_meaning_review` and `claims_allowed` false until that source update is made and the claims gate passes. A review receipt cannot turn synthetic, public replay, single-host, or otherwise unrepresentative results into field validation.

## Acceptance record

Keep the record in the deployment's governed system, not in an unauthenticated issue or chat message. `NOT_RUN` means there is no completed review.

| Field | Initial state |
| --- | --- |
| Review ID, target type, target ID, and exact content hash | `NOT_RUN` |
| Qualification policy reference and SHA-256, plus reviewer eligibility evidence reference and SHA-256 | `NOT_RUN` |
| Independence and conflict-check evidence reference and SHA-256 | `NOT_RUN` |
| Decision, rationale, and UTC timestamp | `NOT_RUN` |
| API receipt ID/hash and chain verification result | `NOT_RUN` |
| Governed source update matching the reviewed hash | `NOT_RUN` |
| Claims gate result on the updated source | `NOT_RUN` |

Never store reviewer tokens, credentials, private qualification documents, or customer evidence in this record. Research and vision claims remain `draft_awaiting_meaning_review` with `claims_allowed=false` until a qualified human's decision is recorded in the governed source and the gate passes.
