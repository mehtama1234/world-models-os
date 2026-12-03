import { test, expect } from "@playwright/test";

test("WorldOS v5 worker and Meaning Review views stay live and responsive", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", msg => { if (msg.type() === "error") errors.push(msg.text()); });
  page.on("pageerror", error => errors.push(error.message));
  const fits = async () => expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.goto("/workers");
  await expect(page.getByRole("heading", { name: "Federated worker mesh" })).toBeVisible();
  await expect(page.getByRole("row", { name: /World_On_Rails_Sim HEALTHY/ })).toBeVisible();
  await expect(page.getByText("Cost / 1,000 certified decisions", { exact: true })).toBeVisible();
  await expect(page.getByText("not representative site evidence", { exact: false })).toBeVisible();
  const routed = page.waitForResponse(r => r.url().endsWith("/workers/route") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Run probe through SLA router" }).click();
  expect((await routed).status()).toBe(200);
  const history = page.waitForResponse(r => r.url().endsWith("/workers/routes?limit=100"));
  const metrics = page.waitForResponse(r => r.url().endsWith("/workers/route-metrics?limit=100"));
  await page.getByLabel("History window").selectOption("100");
  expect((await history).status()).toBe(200);
  const metricsResponse = await metrics;
  expect(await metricsResponse.json()).toMatchObject({ window_size: 100 });
  await expect(page.getByText("Route receipt", { exact: true })).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "Meaning review" }).click();
  await expect(page.getByRole("heading", { name: "Human Meaning Review" })).toBeVisible();
  await expect(page.getByText("claims_allowed: false", { exact: false })).toBeVisible();
  await fits();
  expect(errors).toEqual([]);
});
