import { test, expect, type Page } from "@playwright/test";

function collectErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  return errors;
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

test("s2s home: scale model has no leader crossings, labels stay legible, explode toggles", async ({ page }, info) => {
  const errors = collectErrors(page);
  await page.goto("/s2s");
  const fig = page.getByTestId("s2s-model");
  await expect(fig).toHaveAttribute("data-cross", "0");
  // One focus part only.
  await expect(fig.locator(".fig-desk g.part.focus")).toHaveCount(1);
  const toggle = page.locator("#explode");
  await expect(toggle).toHaveText("[ view : assembled ]");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect(toggle).toHaveText("[ view : exploded ]");
  await page.waitForTimeout(800);
  await expect(fig).toHaveAttribute("data-cross", "0");
  if (info.project.name === "mobile") {
    const crop = fig.locator(".fig-mob .dt");
    await expect(crop.locator("svg")).toBeVisible();
    // Labels are drawn at 14 model units; the crop scale keeps them at 13 px or more.
    expect(Number(await crop.getAttribute("data-scale")) * 14).toBeGreaterThanOrEqual(13);
  } else {
    const desk = fig.locator(".fig-desk");
    expect(Number(await desk.getAttribute("data-scale")) * 14).toBeGreaterThanOrEqual(13);
    const px = await desk.locator("g.lbl text").evaluateAll((els) =>
      els.map((e) => (e as SVGGraphicsElement).getBoundingClientRect().height),
    );
    expect(px.length).toBeGreaterThan(0);
  }
  expect(await noOverflow(page)).toBe(true);
  expect(errors).toEqual([]);
});

test("s2s keyboard focus ring is a 2px ink outline", async ({ page }) => {
  await page.goto("/s2s");
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await expect(skip).toBeFocused();
  const outline = await skip.evaluate((e) => {
    const s = getComputedStyle(e);
    return [s.outlineWidth, s.outlineStyle, s.outlineColor];
  });
  expect(outline).toEqual(["2px", "solid", "rgb(33, 26, 22)"]);
});

test("s2s pages hide the cockpit chrome only while mounted", async ({ page }) => {
  await page.goto("/s2s/evidence");
  await expect(page.locator(".workspace-bar")).toBeHidden();
  await expect(page.getByRole("navigation", { name: "Workspace" })).toBeHidden();
  await page.getByRole("navigation", { name: "Footer" }).getByRole("link", { name: "Workspace" }).click();
  await expect(page).toHaveURL(/\/picking$/);
  await expect(page.locator(".workspace-bar")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Picking cell", exact: true })).toBeVisible();
});

test("s2s how it works: opening a step moves the rust focus to its part", async ({ page }) => {
  await page.goto("/s2s/how");
  await page.getByRole("button", { name: /Decide from finite bounds/ }).click();
  await expect(page.getByText("Code: platform/backend/app/engines/release.py:9-20")).toBeVisible();
  await expect(page.getByTestId("how-focus-part")).toHaveText("Release engine");
  const fig = page.getByTestId("s2s-model");
  await expect(fig).toHaveAttribute("data-cross", "0");
  await expect(fig.locator('.fig-desk g.part.focus[data-part="release"]')).toHaveCount(1);
  expect(await noOverflow(page)).toBe(true);
});

test("s2s evidence: every number carries a file and line, conflicts explain themselves", async ({ page }) => {
  await page.goto("/s2s/evidence");
  await expect(page.locator("tbody tr")).toHaveCount(18);
  await expect(page.getByTestId("s2s-corrected").locator("li")).toHaveCount(2);
  await page.getByRole("button", { name: /Effective site count/ }).click();
  const ins = page.locator("#ins");
  await expect(ins).toContainText("1.47 vs 1.42");
  await expect(ins).toContainText("Source: vision/PAIRED-PROMOTION-RESULTS.md:33");
  expect(await noOverflow(page)).toBe(true);
});

test("s2s picking cell reads the live replay benchmark and ghosts what has no endpoint", async ({ page }) => {
  const errors = collectErrors(page);
  await page.goto("/s2s/picking");
  const table = page.getByTestId("s2s-bench-table");
  await expect(table).toBeVisible();
  await expect(table.locator("tbody tr")).toHaveCount(6);
  const worldos = table.locator('tr[data-row="aWorldOS"]');
  await expect(worldos).toContainText("Site A · 6 checklists");
  await expect(worldos.locator("td").nth(2)).toHaveText("4/6");
  await expect(worldos.locator("td").nth(3)).toHaveText("14");
  await expect(table.locator('tr[data-row="bFrozen gap"] td').nth(3)).toHaveText("36");
  // No endpoint for measured hours: every row shows a ghost, not a number.
  await expect(table.locator('[data-ghost="pilot timing records"]')).toHaveCount(6);
  await expect(table.locator('[data-ghost="release-worthy checklists"]')).toHaveCount(6);
  await worldos.getByRole("button", { name: "WorldOS" }).click();
  await expect(page.locator("#detail")).toContainText("GET /api/v1/picking/release-benchmark");
  await page.getByLabel("Search trial orders").fill("frozen");
  await expect(table.locator("tbody tr")).toHaveCount(2);
  expect(await noOverflow(page)).toBe(true);
  expect(errors).toEqual([]);
});

test("s2s picking cell shows loading, error with retry, and empty states from request state", async ({ page }) => {
  let fail = true;
  await page.route("**/api/v1/picking/release-benchmark", async (route) => {
    if (fail) return route.fulfill({ status: 503, contentType: "application/json", body: '{"detail":"unavailable"}' });
    await new Promise((r) => setTimeout(r, 600));
    return route.continue();
  });
  await page.route("**/api/v1/picking/studies", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: "[]" }),
  );
  await page.goto("/s2s/picking");
  const alert = page.locator('#view [role="alert"]');
  await expect(alert).toContainText("could not load the replay benchmark");
  await expect(page.getByTestId("s2s-study-count")).toHaveText("0");
  await expect(page.getByText("No study yet. Freeze a comparison to start one.")).toBeVisible();
  fail = false;
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.locator('#view [data-state="loading"]')).toBeVisible();
  await expect(page.getByTestId("s2s-bench-table")).toBeVisible();
  await expect(page.locator("#app-h")).toBeFocused();

  await page.unroute("**/api/v1/picking/release-benchmark");
  await page.route("**/api/v1/picking/release-benchmark", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        scores: [],
        panels: [],
        sha256: "0",
        protocol: { panel_size: 5, allowed_failed_pairs: 1, miss_cost: 10, unnecessary_hold_cost: 1 },
      }),
    }),
  );
  await page.route("**/api/v1/picking/site-transfer", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ sites: [], scores: [], hold_count: 0, release_count: 0, sha256: "0" }),
    }),
  );
  await page.reload();
  await expect(page.locator('#view [data-state="empty"]')).toContainText("no complete checklists");
});

test("s2s deck: arrow keys, 16:9 stage, phone slide text and full screen", async ({ page }, info) => {
  await page.goto("/s2s/deck");
  const count = page.getByTestId("deck-count");
  await expect(count).toHaveText("1 / 5");
  await page.keyboard.press("ArrowRight");
  await expect(count).toHaveText("2 / 5");
  await page.keyboard.press("ArrowLeft");
  await expect(count).toHaveText("1 / 5");
  await page.getByRole("button", { name: "Slide 4: What is not proven" }).click();
  await expect(page).toHaveURL(/#s4$/);
  const stage = await page.locator(".stage-box").boundingBox();
  expect(stage).not.toBeNull();
  const inner = await page.locator(".slide.on").boundingBox();
  expect(Math.abs(inner!.width / inner!.height - 16 / 9)).toBeLessThan(0.02);
  const notes = page.getByTestId("deck-notes");
  if (info.project.name === "mobile") {
    await expect(notes).toBeVisible();
    await expect(notes).toContainText("Miss tolerance · source: partner protocol");
  } else {
    await expect(notes).toBeHidden();
  }
  const fullBtn = page.getByRole("button", { name: "Full screen" });
  await fullBtn.click();
  await expect(page.getByRole("button", { name: "Exit full screen" })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Exit full screen" }).click();
  await expect(page.getByRole("button", { name: "Full screen" })).toBeVisible();
  expect(await noOverflow(page)).toBe(true);
});
