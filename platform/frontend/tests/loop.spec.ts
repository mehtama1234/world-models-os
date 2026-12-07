import { test, expect } from "@playwright/test";

test("closed-loop orchestrator completes 6-stage draft run and halts cleanly on exp027 split leak without overflow", async ({
  page,
}) => {
  const unexpectedErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      unexpectedErrors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => unexpectedErrors.push(err.message));

  async function fits() {
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  }

  await page.goto("/loop");
  await expect(
    page.getByRole("heading", {
      name: "Closed-Loop Control-Plane Orchestrator",
    }),
  ).toBeVisible();
  await fits();

  // 1. Run clean 6-stage closed-loop pipeline -> expect COMPLETED_DRAFT_ONLY
  const cleanRespPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/loop/execute") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Run closed-loop pipeline", exact: true })
    .click();
  const cleanResp = await cleanRespPromise;
  expect(cleanResp.status(), await cleanResp.text()).toBe(200);

  await expect(page.getByTestId("loop-status")).toHaveText(
    "COMPLETED_DRAFT_ONLY",
  );
  await expect(page.getByTestId("loop-sha256")).toHaveText(/^[0-9a-f]{64}$/);
  await expect(page.getByTestId("loop-stages").locator("tbody tr")).toHaveCount(
    6,
  );
  await expect(
    page.getByRole("button", {
      name: "Download closed-loop bundle JSON",
      exact: true,
    }),
  ).toBeVisible();
  await fits();

  // 2. Simulate exp027 split-leak halt -> expect HALTED_GOVERNANCE_GATE alert
  const leakRespPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/loop/execute") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", {
      name: "Simulate exp027 split-leak halt",
      exact: true,
    })
    .click();
  const leakResp = await leakRespPromise;
  expect(leakResp.status(), await leakResp.text()).toBe(200);

  const haltAlert = page.getByTestId("loop-halt-alert");
  await expect(haltAlert).toBeVisible();
  await expect(haltAlert).toContainText("HALTED_GOVERNANCE_GATE");
  await expect(haltAlert).toContainText("retrain_recipe_compile");
  await expect(page.getByTestId("loop-stages").locator("tbody tr")).toHaveCount(
    6,
  );
  await fits();

  // 3. Verify zero horizontal overflow on mobile viewport
  await page.setViewportSize({ width: 390, height: 844 });
  await fits();

  expect(unexpectedErrors).toEqual([]);
});
