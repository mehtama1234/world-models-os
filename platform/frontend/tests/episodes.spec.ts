import { expect, test } from "@playwright/test";

test("register metadata-only episode and surface its unverified evidence status", async ({ page }) => {
  const unique = Date.now();
  const episodeId = `browser-episode-${unique}`;
  const sourceHash = "a".repeat(48) + unique.toString(16).padStart(16, "0");
  await page.goto("/episodes");
  await expect(page.getByRole("heading", {name: "Register an episode manifest"})).toBeVisible();

  const values: Record<string, string> = {
    "Site ID": "browser-site",
    "Task family": "bin-picking",
    "Episode ID": episodeId,
    "Source episode SHA-256": sourceHash,
    "Physical run reference": `browser-run-${unique}`,
    "Policy revision": "policy-browser-r1",
    "Setup ID": "cell-browser-1",
    "Sampling frame reference": `frame-browser-${unique}`,
    "Consent record reference": "consent-browser-1",
    "Privacy review reference": "privacy-browser-1",
    "Retention policy reference": "retention-browser-1",
  };
  for (const [label, value] of Object.entries(values)) {
    await page.getByLabel(label, {exact: true}).fill(value);
  }
  await page.getByLabel("Study reference (required for linked observations)", {exact: true}).fill("study-half-link");
  await page.getByRole("button", {name: "Register metadata manifest"}).click();
  await expect(page.getByText("Enter the study and trial references together, or leave both blank.")).toBeVisible();
  await page.getByLabel("Study reference (required for linked observations)", {exact: true}).fill("");
  await page.getByLabel("Recorded at", {exact: true}).fill("2026-12-04T09:30");
  const responseWait = page.waitForResponse(response =>
    response.request().method() === "POST" && response.url().endsWith("/episodes"),
  );
  await page.getByRole("button", {name: "Register metadata manifest"}).click();
  const response = await responseWait;
  expect(response.ok()).toBeTruthy();
  const receipt = await response.json();
  await expect(page.getByTestId("episode-manifest-id")).toHaveText(receipt.episode_manifest_id);
  await expect(page.getByText("OPERATOR_SUPPLIED_UNVERIFIED")).toBeVisible();
  await expect(page.getByText("Source-verification receipt: NOT_PROVIDED; content: NOT_FETCHED")).toBeVisible();
  await expect(page.getByText("NOT_ESTABLISHED_BY_MANIFEST")).toBeVisible();
  await expect(page.getByText("Raw media accepted: false.")).toBeVisible();
});

test("carry the manifest ID into a matching picking observation", async ({ page, request }, info) => {
  const unique = Date.now();
  const site = `browser-site-${info.project.name}`;
  const runRef = `browser-linked-run-${unique}`;
  const studyResponse = await request.post("/api/v1/picking/studies", {data: {
    study_key: `manifest-ui-${info.project.name}-${unique}`,
    cell: "browser-cell",
    site,
    task_family: "bin-picking",
    gripper: "test-gripper",
    incumbent: "policy-a",
    candidate: "policy-b",
    forecast_source: "browser fixture",
    conditions: [{setup: "setup-browser-1", incumbent_probability: .1,
      candidate_probability: .2, minutes_per_trial: 1}],
  }});
  expect(studyResponse.ok()).toBeTruthy();
  const study = await studyResponse.json();
  const trial = study.next_trial;
  const sourceHash = "b".repeat(48) + unique.toString(16).padStart(16, "0");

  await page.goto("/episodes");
  const fields: Record<string, string> = {
    "Site ID": site,
    "Task family": "bin-picking",
    "Episode ID": `linked-episode-${unique}`,
    "Source episode SHA-256": sourceHash,
    "Receipt reference": `partner-receipt-${unique}`,
    "Receipt SHA-256": "c".repeat(64),
    "Source SHA-256 recorded in receipt": sourceHash,
    "Physical run reference": runRef,
    "Policy revision": trial.revision,
    "Setup ID": trial.setup,
    "Sampling frame reference": `linked-frame-${unique}`,
    "Study reference (required for linked observations)": study.study.study_id,
    "Trial reference (required for linked observations)": trial.trial_id,
    "Consent record reference": "linked-consent-1",
    "Privacy review reference": "linked-privacy-1",
    "Retention policy reference": "linked-retention-1",
  };
  for (const [label, value] of Object.entries(fields)) {
    await page.getByLabel(label, {exact: true}).fill(value);
  }
  await page.getByLabel("Recorded at", {exact: true}).fill("2026-12-04T09:30");
  const manifestResponse = page.waitForResponse(response =>
    response.request().method() === "POST" && response.url().endsWith("/episodes"),
  );
  await page.getByRole("button", {name: "Register metadata manifest"}).click();
  const manifestResult = await (await manifestResponse).json();
  const manifestId = manifestResult.episode_manifest_id as string;
  expect(manifestResult.study_ref).toBe(study.study.study_id);
  expect(manifestResult.trial_ref).toBe(trial.trial_id);
  expect(manifestResult.source_hash_status).toBe("OPERATOR_SUPPLIED_UNVERIFIED");
  expect(manifestResult.source_verification_receipt_ref).toBe(`partner-receipt-${unique}`);
  expect(manifestResult.source_verification_receipt_link_status).toBe("REFERENCE_RECORDED_UNVERIFIED");
  expect(manifestResult.source_verification_receipt_content_status).toBe("NOT_FETCHED");

  await page.goto(`/picking?study=${encodeURIComponent(study.study.study_id)}`);
  await page.getByLabel("Physical run log or evidence reference", {exact: true}).fill(runRef);
  await page.getByLabel("Episode manifest ID (required for production observations)", {exact: true}).fill(manifestId);
  await page.getByLabel("Operator", {exact: true}).fill("browser fixture");
  const localTime = await page.evaluate(() => {
    const value = new Date();
    return new Date(value.getTime() - value.getTimezoneOffset() * 60_000)
      .toISOString().slice(0, -1);
  });
  await page.getByLabel("Measurement time (local)", {exact: true}).fill(localTime);
  await page.getByLabel("Items lifted", {exact: true}).fill("1");
  await page.getByLabel("Cycle seconds", {exact: true}).fill("2.4");
  const outcomeResponse = page.waitForResponse(response =>
    response.request().method() === "POST" && response.url().endsWith("/observation"),
  );
  await page.getByRole("button", {name: "Pair observation", exact: true}).click();
  const outcome = await (await outcomeResponse).json();
  const observation = outcome.trials.find((row: {trial_id: string}) => row.trial_id === trial.trial_id).observation;
  expect(observation.episode_manifest_id).toBe(manifestId);
  expect(observation.study_ref).toBe(study.study.study_id);
  expect(observation.trial_ref).toBe(trial.trial_id);
  expect(observation.episode_manifest_binding_status).toBe("REFERENCE_MATCHED_SOURCE_UNVERIFIED");
  expect(observation.source_verification_receipt_ref).toBe(`partner-receipt-${unique}`);
  expect(observation.source_verification_receipt_sha256).toBe("c".repeat(64));
  expect(observation.source_verification_claimed_source_sha256).toBe(sourceHash);
  expect(observation.source_verification_receipt_link_status).toBe("REFERENCE_RECORDED_UNVERIFIED");
  expect(observation.source_verification_receipt_content_status).toBe("NOT_FETCHED");
  expect(observation.field_validation_status).toBe("NOT_ESTABLISHED_BY_MANIFEST");
});
