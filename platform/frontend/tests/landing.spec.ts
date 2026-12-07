import { test, expect } from "@playwright/test";

test("public landing explains the platform and opens live workspace features", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Give every decision a world it can answer to." })).toBeVisible();
  await expect(page.getByText("A passing software check does not establish physical safety or field readiness.")).toBeVisible();
  await expect(page.getByRole("link", { name: /Open the workspace/ }).first()).toHaveAttribute("href", "/app");
  await expect(page.getByRole("link", { name: "Explore worker mesh" })).toHaveAttribute("href", "/workers");
  await page.getByRole("link", { name: "Open the workspace" }).first().click();
  await expect(page).toHaveURL(/\/app$/);
  await expect(page.getByRole("heading", { name: "World model observatory" })).toBeVisible();
  await expect(page.getByTestId("platform-readiness")).toBeVisible();
});

test("landing layout fits narrow viewports", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Give every decision a world it can answer to." })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
