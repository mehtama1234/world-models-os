import { test, expect } from "@playwright/test";
import ledger from "../../../papers/findings-ledger.json";
test("dashboard preserves readiness diagnostics returned with HTTP 503", async ({ page }) => {
  let calls = 0;
  await page.route("**/api/v1/ready", async (route) => {
    calls += 1;
    if (calls === 1) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "ready",
          checks: { database: "ready", api_write_authorization: "configured" },
          scope: "application checks only",
        }),
      });
      return;
    }
    if (calls > 2) {
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ detail: "simulated readiness transport failure" }),
      });
      return;
    }
    await route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({
        status: "not_ready",
        checks: {
          database: "unavailable",
          production_persistence: "development_only",
          api_write_authorization: "misconfigured",
          metrics_scrape_authorization: "configured",
        },
        scope: "application database and authorization configuration only; physical readiness is not checked",
      }),
    });
  });
  await page.goto("/app");
  await expect(page.getByTestId("readiness-status")).toHaveText("READY");
  await expect(page.getByTestId("readiness-checked-at")).toBeVisible();
  await page.getByRole("button", { name: "Refresh readiness" }).click();
  await expect(page.getByTestId("readiness-status")).toHaveText("NOT_READY");
  await expect(page.getByTestId("platform-readiness").getByText("database", { exact: true })).toBeVisible();
  await expect(page.getByTestId("platform-readiness").getByText("unavailable", { exact: true })).toBeVisible();
  await expect(page.getByTestId("platform-readiness").getByText("api write authorization", { exact: true })).toBeVisible();
  await expect(page.getByTestId("platform-readiness").getByText("misconfigured", { exact: true })).toBeVisible();
  await expect(page.getByTestId("readiness-scope")).toContainText("physical readiness is not checked");
  await page.getByRole("button", { name: "Refresh readiness" }).click();
  await expect(page.getByTestId("readiness-status")).toHaveText("STALE");
  await expect(page.getByText("simulated readiness transport failure", { exact: true })).toBeVisible();
});

test("five live views, safety intervention and persisted remediation", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  async function clickAndAwaitRun(button: string, endpoint: string) {
    const response = page.waitForResponse(
      (r) => r.url().endsWith(endpoint) && r.request().method() === "POST",
      { timeout: 45000 },
    );
    await page.getByRole("button", { name: button, exact: true }).click();
    const result = await response;
    expect(result.status(), await result.text()).toBe(200);
  }
  async function fits() {
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  }
  await page.goto("/app");
  await expect(page.getByTestId("readiness-status")).toHaveText("READY");
  await expect(page.getByTestId("platform-readiness")).toContainText("database");
  await expect(page.getByTestId("platform-readiness")).toContainText("ready");
  await expect(page.getByTestId("readiness-scope")).toContainText("physical readiness are not checked");
  await expect(page.getByText(`${ledger.papers.length} findings`, { exact: false })).toBeVisible();
  await page.getByRole("searchbox").fill("fast-wam");
  await expect(page.getByText("1 finding", { exact: false })).toBeVisible();
  await expect(
    page.getByRole("cell", { name: "Fast-WAM", exact: true }),
  ).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "Counterfactual studio" }).click();
  await expect(page.getByText("Rollout completed")).toBeVisible();
  await page.getByLabel("Forcing mode").selectOption("teacher_forcing");
  await expect(page.getByText("Rollout completed")).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "Runtime monitor" }).click();
  await expect(page.getByText("Telemetry connected")).toBeVisible();
  await page.getByRole("button", { name: "Step runtime" }).click();
  await expect(
    page.getByText("NOMINAL_FAST_WAM", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Inject OOD" }).click();
  await expect(
    page.getByText("ASYNC_OOD_WARNING", { exact: true }),
  ).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "Executable sandbox" }).click();
  await expect(
    page.getByRole("button", { name: "Run dry-run", exact: true }),
  ).toBeEnabled({ timeout: 20000 });
  await clickAndAwaitRun("Run dry-run", "/sandbox/dry-run");
  await expect(
    page.getByText("First invariant violation at step 2"),
  ).toBeVisible();
  await page
    .getByLabel("Actual state from observation")
    .fill('{"admins":["ops-bot"],"locked":false}');
  await clickAndAwaitRun("Submit counterexample", "/sandbox/counterexample");
  await expect(page.getByText("Regression saved")).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "TruthBench", exact: true }).click();
  await clickAndAwaitRun("Run certification", "/truthbench/runs");
  await expect(
    page.getByText("Visual-proxy inversion.", { exact: true }),
  ).toBeVisible();
  await clickAndAwaitRun("Run closed-loop flywheel", "/flywheel/remediate");
  await expect(
    page.getByRole("heading", { name: "Regression verified" }),
  ).toBeVisible();
  await fits();
  expect(errors).toEqual([]);
});

test("compute budget compares editable scenarios without authenticating inputs", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/app");
  await expect(page.getByRole("heading", { name: "Compute and latency scenario" })).toBeVisible();
  await page.getByLabel("Compute · ms/evaluation").nth(0).fill("8");
  await page.getByLabel("Input basis").nth(1).selectOption("target_measurement");
  await page.getByLabel("Source reference").fill("evidence://target-device/run-1");
  await page.getByLabel("Source SHA-256").fill("a".repeat(64));
  const response = page.waitForResponse((r) =>
    r.url().endsWith("/economics/compare") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Calculate scenario" }).click();
  const result = await response;
  expect(result.status(), await result.text()).toBe(200);
  const video = page.getByRole("row", { name: /Video diffusion/ });
  await expect(video.getByRole("cell").nth(2)).toHaveText("8.00");
  const flow = page.getByRole("row", { name: /Flow Map/ });
  await expect(flow.getByText("CALLER SUPPLIED UNVERIFIED")).toBeVisible();
  await expect(page.getByText(/Decision: SCENARIO_ONLY; authenticated: false/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(errors).toEqual([]);
});
