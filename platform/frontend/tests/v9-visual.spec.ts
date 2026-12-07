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

test("v9 status pills and command palette jump from /app to /audit without overflow", async ({
  page,
}) => {
  const errors = attachErrorCollector(page);

  await page.goto("/app");
  await expect(page.getByTestId("status-ready-pill")).toBeVisible();
  await expect(page.getByTestId("status-epistemic-pill")).toContainText(
    "DRAFT_ONLY",
  );
  await assertNoHorizontalOverflow(page);

  await page.getByTestId("cmdk-trigger").click();
  const dialog = page.getByTestId("cmdk-dialog");
  await expect(dialog).toBeVisible();

  const input = page.getByTestId("cmdk-input");
  await input.fill("Audit");

  const auditOption = dialog
    .locator('[role="option"], button, a')
    .filter({ hasText: /\/audit|Audit/i })
    .first();
  await expect(auditOption).toBeVisible();
  await auditOption.click();

  await expect(page).toHaveURL(/\/audit$/);
  await assertNoHorizontalOverflow(page);

  await page.setViewportSize({ width: 390, height: 844 });
  await assertNoHorizontalOverflow(page);

  expect(errors).toEqual([]);
});

test("v9 /loop renders interactive 6-node SVG DAG above stage table without overflow", async ({
  page,
}) => {
  const errors = attachErrorCollector(page);

  await page.goto("/loop");
  await assertNoHorizontalOverflow(page);

  const respPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/loop/execute") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Run closed-loop pipeline", exact: true })
    .click();
  const resp = await respPromise;
  expect(resp.status(), await resp.text()).toBe(200);

  const dagSvg = page.getByTestId("loop-dag-svg");
  await expect(dagSvg).toBeVisible();
  await expect(dagSvg.locator('[data-testid="loop-dag-node"]')).toHaveCount(6);
  await expect(
    page.getByRole("link", { name: "Inspect hash-chained audit ledger" }),
  ).toHaveAttribute("href", "/audit");
  await assertNoHorizontalOverflow(page);

  await page.setViewportSize({ width: 390, height: 844 });
  await assertNoHorizontalOverflow(page);

  expect(errors).toEqual([]);
});

test("v9 /arena renders responsive SVG Pareto scatter plot with plotted adapter points without overflow", async ({
  page,
}) => {
  const errors = attachErrorCollector(page);

  await page.goto("/arena");
  await assertNoHorizontalOverflow(page);

  const respPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/arena/compare") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Run Pareto comparison", exact: true })
    .click();
  const resp = await respPromise;
  expect(resp.status(), await resp.text()).toBe(200);

  const scatterSvg = page.getByTestId("arena-pareto-svg");
  await expect(scatterSvg).toBeVisible();
  await expect(
    scatterSvg.locator('[data-testid="arena-pareto-point"]'),
  ).toHaveCount(6);
  await expect(
    scatterSvg.locator('[data-testid="arena-pareto-frontier-line"]'),
  ).toBeVisible();
  await expect(page.getByTestId("arena-pareto-detail")).toBeVisible();
  await assertNoHorizontalOverflow(page);

  await page.setViewportSize({ width: 390, height: 844 });
  await assertNoHorizontalOverflow(page);

  expect(errors).toEqual([]);
});
