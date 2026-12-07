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

test("v10 /frontier renders 12-trend WorldModelChain board with interactive trend selection and zero overflow on desktop & mobile", async ({
  page,
}) => {
  const errors = attachErrorCollector(page);

  await page.goto("/frontier");
  await expect(
    page.getByRole("heading", {
      name: "World models: mechanism, system, evaluation",
    }),
  ).toBeVisible();
  await expect(page.getByTestId("frontier-epistemic-banner")).toContainText(
    "draft_awaiting_meaning_review",
  );

  const board = page.getByTestId("frontier-world-models-board");
  await expect(board).toBeVisible();

  const tiles = board.locator('[data-testid="wmc-trend-tile"]');
  await expect(tiles).toHaveCount(12);

  const detailTitle = board.getByTestId("wmc-trend-title");
  await expect(detailTitle).toContainText(
    "Receding-horizon control with learned world models",
  );

  // Click trend #10 ("Grade physics, not polish") and verify detail panel updates cleanly.
  const physicsTile = tiles.nth(9);
  await physicsTile.click();
  await expect(physicsTile).toHaveAttribute("aria-pressed", "true");
  await expect(detailTitle).toContainText(
    "Physics tests, control probes and what-if evaluation",
  );
  await expect(board.getByTestId("wmc-trend-detail")).toContainText("57.6%");

  await assertNoHorizontalOverflow(page);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(board).toBeVisible();
  await assertNoHorizontalOverflow(page);

  expect(errors).toEqual([]);
});

test("v10 /dossier renders Signal Desk EvidenceKindMatrix and FalsifierGauge after building live dossier without overflow", async ({
  page,
}) => {
  const errors = attachErrorCollector(page);

  await page.goto("/dossier");
  await assertNoHorizontalOverflow(page);

  const dossierRespPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/dossier/build") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Build live decision dossier", exact: true })
    .click();
  const dossierResp = await dossierRespPromise;
  expect(dossierResp.status(), await dossierResp.text()).toBe(200);

  const charts = page.getByTestId("dossier-signal-desk-charts");
  await expect(charts).toBeVisible();
  await assertNoHorizontalOverflow(page);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(charts).toBeVisible();
  await assertNoHorizontalOverflow(page);

  expect(errors).toEqual([]);
});

test("v10 /arena renders Signal Desk LatencyWaterfallBar alongside ParetoScatterPlot without overflow", async ({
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

  await expect(page.getByTestId("arena-pareto-svg")).toBeVisible();
  const waterfall = page.getByTestId("arena-latency-waterfall");
  await expect(waterfall).toBeVisible();
  await assertNoHorizontalOverflow(page);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(waterfall).toBeVisible();
  await assertNoHorizontalOverflow(page);

  expect(errors).toEqual([]);
});
