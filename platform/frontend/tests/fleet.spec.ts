import { test, expect } from "@playwright/test";
import { createHash } from "node:crypto";

test("multi-site fleet rollout rolls back, re-certifies synthetic episodes, and resumes through the cockpit", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (err) => errors.push(err.message));

  async function fits() {
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  }

  await page.goto("/fleet");
  await fits();

  // 1. Blocked passport is rejected by the zero-trust fleet gate (HTTP 409)
  await page.getByRole("button", { name: "Test zero-trust blocked gate" }).click();
  await expect(page.getByTestId("fleet-gate-rejection")).toBeVisible({
    timeout: 15000,
  });
  await expect(page.getByTestId("fleet-gate-rejection")).toContainText("BLOCKED");

  // 2. Certified passport launches progressive rollout at SHADOW
  const deploymentResponsePromise = page.waitForResponse((response) =>
    response.url().endsWith("/api/v1/fleet/deployments") &&
    response.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Launch certified fleet rollout" })
    .click();
  const deploymentResponse = await deploymentResponsePromise;
  expect(deploymentResponse.status()).toBe(200);
  const deployment = await deploymentResponse.json();
  await expect(page.getByTestId("fleet-status")).toHaveText("ACTIVE", {
    timeout: 15000,
  });
  await expect(page.getByTestId("fleet-stage")).toHaveText("SHADOW");
  await expect(page.getByTestId("fleet-event-integrity")).toContainText(
    "VERIFIED",
  );
  await expect(page.getByTestId("fleet-event-integrity")).toContainText(
    "1 immutable events verified",
  );
  await fits();

  // 3. Promote SHADOW -> CANARY_10
  await page.getByRole("button", { name: "Promote next stage" }).click();
  await expect(page.getByTestId("fleet-stage")).toHaveText("CANARY_10");

  // 4. Inject Site B dynamics shift & latency breach -> automatic rollback + acquisition recipe
  await page
    .getByRole("button", { name: "Inject Site B drift & latency breach" })
    .click();
  await expect(page.getByTestId("fleet-status")).toHaveText("HALTED_ROLLBACK");
  await expect(page.getByTestId("site-row-external_warehouse_b")).toContainText(
    "ROLLED_BACK",
  );
  await expect(page.getByTestId("fleet-auto-acquisition")).toBeVisible();
  await expect(page.getByTestId("fleet-auto-acquisition")).toContainText(
    "external_warehouse_b",
  );
  await expect(page.getByTestId("fleet-event-integrity")).toContainText(
    "3 immutable events verified",
  );
  await expect(page.getByRole("heading", { name: "Re-certify and resume external_warehouse_b" })).toBeVisible();
  await expect(page.getByLabel("Sealed physical certificate ID")).toBeVisible();
  await fits();

  // Prepare synthetic, linked episode evidence after rollback, then submit the
  // fresh-certificate recovery through the UI rather than calling /resume directly.
  const backend = "http://127.0.0.1:8099/api/v1";
  const suffix = crypto.randomUUID();
  const studyKey = `ui-recovery-${suffix}`;
  const site = "external_warehouse_b";
  const taskFamily = "bin_picking";
  const studyResponse = await page.request.post(`${backend}/picking/studies`, {
    data: {
      study_key: studyKey,
      cell: site,
      site,
      task_family: taskFamily,
      gripper: "synthetic-e2e-gripper",
      incumbent: deployment.incumbent_revision,
      candidate: deployment.candidate_revision,
      forecast_source: "synthetic-recovery-e2e",
      metric: "pick_success",
      release_rule: { allowed_failed_pairs: 0 },
      conditions: [1, 2, 3].map((index) => ({
        setup: `synthetic-recovery-pair-${index}`,
        incumbent_probability: 0.7,
        candidate_probability: 0.7,
        minutes_per_trial: 1,
      })),
    },
  });
  expect(studyResponse.status()).toBe(200);
  const study = await studyResponse.json();
  const episodeEvidence: Array<{
    episode_id: string;
    source_episode_hash: string;
    physical_run_ref: string;
    episode_manifest_id: string;
  }> = [];
  for (const [index, trial] of study.trials.entries()) {
    const physicalRunRef = `${studyKey}-run-${index}`;
    const sourceSha256 = createHash("sha256")
      .update(`${studyKey}:${physicalRunRef}`)
      .digest("hex");
    const episodeId = `${studyKey}-episode-${index}`;
    const now = new Date().toISOString();
    const manifestResponse = await page.request.post(`${backend}/episodes`, {
      data: {
        site,
        task_family: taskFamily,
        episode_id: episodeId,
        source_episode_sha256: sourceSha256,
        physical_run_ref: physicalRunRef,
        policy_revision: trial.revision,
        study_ref: study.study.study_id,
        trial_ref: trial.trial_id,
        setup_id: trial.setup,
        sampling_frame_ref: `${studyKey}-frame`,
        recorded_at: now,
        consent_record_ref: `${studyKey}-consent`,
        privacy_review_ref: `${studyKey}-privacy`,
        retention_policy_ref: `${studyKey}-retention`,
      },
    });
    expect(manifestResponse.status()).toBe(200);
    const manifest = await manifestResponse.json();
    const observationResponse = await page.request.post(
      `${backend}/picking/studies/${study.study.study_id}/trials/${trial.trial_id}/observation`,
      {
        data: {
          physical_run_ref: physicalRunRef,
          operator: "synthetic-e2e-operator",
          measured_at: new Date().toISOString(),
          items_lifted: 1,
          pick_succeeded: true,
          cycle_seconds: 1,
          intervened: false,
          episode_manifest_id: manifest.episode_manifest_id,
        },
      },
    );
    expect(observationResponse.status()).toBe(200);
    episodeEvidence.push({
      episode_id: episodeId,
      source_episode_hash: sourceSha256,
      physical_run_ref: physicalRunRef,
      episode_manifest_id: manifest.episode_manifest_id,
    });
  }
  const certificateResponse = await page.request.post(
    `${backend}/picking/studies/${study.study.study_id}/decision`,
  );
  expect(certificateResponse.status()).toBe(200);
  const certificate = await certificateResponse.json();
  expect(certificate.decision.state).toBe("RELEASE");

  await page.getByLabel("Sealed physical certificate ID").fill("missing-recovery-certificate");
  let recoveryRequests = 0;
  page.on("request", (request) => {
    if (request.url().includes(`/fleet/deployments/${deployment.deployment_id}/resume`)) {
      recoveryRequests += 1;
    }
  });
  await page.getByLabel("Training episodes (JSON)").fill("not-json");
  await page.getByLabel("Validation episodes (JSON)").fill("[]");
  await page.getByRole("button", { name: "Run fresh kernel cycle and resume in shadow" }).click();
  await expect(page.getByText("Training episodes must be valid JSON.", { exact: true })).toBeVisible();
  expect(recoveryRequests).toBe(0);

  await page.getByLabel("Training episodes (JSON)").fill(JSON.stringify([episodeEvidence[1], episodeEvidence[3]]));
  await page.getByLabel("Validation episodes (JSON)").fill(JSON.stringify([episodeEvidence[5]]));
  const rejectedRecoveryPromise = page.waitForResponse((response) =>
    response.url().includes(`/fleet/deployments/${deployment.deployment_id}/resume`) &&
    response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Run fresh kernel cycle and resume in shadow" }).click();
  const rejectedRecovery = await rejectedRecoveryPromise;
  expect(rejectedRecovery.status()).toBe(409);
  await expect(page.getByText(
    "Physical release certificate integrity verification failed",
    { exact: true },
  )).toBeVisible();
  await expect(page.getByLabel("Training episodes (JSON)")).toHaveValue(
    JSON.stringify([episodeEvidence[1], episodeEvidence[3]]),
  );
  await expect(page.getByLabel("Validation episodes (JSON)")).toHaveValue(
    JSON.stringify([episodeEvidence[5]]),
  );

  await page.getByLabel("Sealed physical certificate ID").fill(certificate.decision_id);
  const recoveryResponsePromise = page.waitForResponse((response) =>
    response.url().includes(`/fleet/deployments/${deployment.deployment_id}/resume`) &&
    response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Run fresh kernel cycle and resume in shadow" }).click();
  const recoveryResponse = await recoveryResponsePromise;
  expect(recoveryResponse.status()).toBe(200);
  await expect(page.getByTestId("fleet-status")).toHaveText("ACTIVE");
  await expect(page.getByTestId("site-row-external_warehouse_b")).toContainText("HEALTHY");
  await expect(page.getByTestId("fleet-stage")).toHaveText("SHADOW");
  await expect(page.getByTestId("fleet-event-integrity")).toContainText("4 immutable events verified");
  await expect(page.getByTestId("fleet-auto-acquisition")).toHaveCount(0);
  await fits();

  // Note: the intentional 409 from Test zero-trust blocked gate logs a browser resource error;
  // assert no unexpected pageerrors or non-409 console errors occurred.
  const unexpected = errors.filter((e) => !e.includes("409"));
  expect(unexpected).toEqual([]);
});
