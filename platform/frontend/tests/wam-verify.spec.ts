import { test, expect, type Page } from "@playwright/test";

function attachErrorCollector(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      errors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => errors.push(err.message));
  return errors;
}

async function assertNoHorizontalOverflow(page: Page) {
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
}

test("/wam-verify runs ReCoSplat render-and-compare presets and DriveMoT WAM deployment gate presets with zero errors", async ({
  page,
}) => {
  const errors = attachErrorCollector(page);

  await page.goto("/wam-verify");
  await expect(
    page.getByRole("heading", {
      name: "Online WAM & Render-and-Compare Console",
    }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "WAM Verify" })).toBeVisible();

  // Auto-run on mount evaluates healthy stream + pruned WAM gate.
  const rcVerdict = page.getByTestId("rc-stream-verdict");
  const wamVerdict = page.getByTestId("wam-gate-verdict");
  await expect(rcVerdict).toHaveText("PASS_ONLINE_CONSISTENCY");
  await expect(wamVerdict).toHaveText("PASS_WAM_DEPLOYMENT_GATE");

  // Verify SVG timeline, KV budget bar, hashes, and epistemic badges.
  await expect(page.getByTestId("rc-timeline-svg")).toBeVisible();
  await expect(page.getByTestId("rc-kv-budget-bar")).toBeVisible();
  await expect(page.getByTestId("rc-summary-sha256")).toBeVisible();
  await expect(page.getByTestId("wam-gate-sha256")).toBeVisible();
  await expect(page.getByTestId("wam-invariant-grid")).toBeVisible();
  await expect(page.getByTestId("wam-recommended-action")).toBeVisible();
  await expect(page.getByText("hardware_validated: false").first()).toBeVisible();
  await expect(page.getByText("claims_allowed: false").first()).toBeVisible();

  await assertNoHorizontalOverflow(page);

  // Pose Drift Breach (Frame #3) -> DRIFT_HALT_ROLLOUT and coupled Panel B block.
  const driftResp = page.waitForResponse(
    (r) =>
      r.url().includes("/verification/render-compare") &&
      r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page.getByTestId("preset-pose-drift").click();
  expect((await driftResp).status()).toBe(200);
  await expect(rcVerdict).toHaveText("DRIFT_HALT_ROLLOUT");
  await expect(wamVerdict).toHaveText("BLOCK_CORRUPTION_OR_DRIFT");

  // KV-Cache >12 GiB Breach -> VRAM_BUDGET_BREACH.
  const kvResp = page.waitForResponse(
    (r) =>
      r.url().includes("/verification/render-compare") &&
      r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page.getByTestId("preset-kv-breach").click();
  expect((await kvResp).status()).toBe(200);
  await expect(rcVerdict).toHaveText("VRAM_BUDGET_BREACH");

  // Restore Healthy Online Stream -> PASS_ONLINE_CONSISTENCY + PASS_WAM_DEPLOYMENT_GATE.
  const healthyResp = page.waitForResponse(
    (r) =>
      r.url().includes("/verification/render-compare") &&
      r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page.getByTestId("preset-healthy-stream").click();
  expect((await healthyResp).status()).toBe(200);
  await expect(rcVerdict).toHaveText("PASS_ONLINE_CONSISTENCY");
  await expect(wamVerdict).toHaveText("PASS_WAM_DEPLOYMENT_GATE");

  // Unpruned Visual Expert (+32 ms tax) -> BLOCK_UNPRUNED_EXPERT_TAX.
  const unprunedResp = page.waitForResponse(
    (r) =>
      r.url().includes("/verification/wam-gate") &&
      r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page.getByTestId("preset-wam-unpruned").click();
  expect((await unprunedResp).status()).toBe(200);
  await expect(wamVerdict).toHaveText("BLOCK_UNPRUNED_EXPERT_TAX");

  // Pruned DINOv3 Expert -> PASS_WAM_DEPLOYMENT_GATE.
  const prunedResp = page.waitForResponse(
    (r) =>
      r.url().includes("/verification/wam-gate") &&
      r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page.getByTestId("preset-wam-pruned").click();
  expect((await prunedResp).status()).toBe(200);
  await expect(wamVerdict).toHaveText("PASS_WAM_DEPLOYMENT_GATE");

  // Verify no horizontal overflow on mobile viewport as well.
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByTestId("rc-timeline-svg")).toBeVisible();
  await assertNoHorizontalOverflow(page);

  expect(errors).toEqual([]);
});
