import {test, expect} from "@playwright/test";

test("inspect paired hardware outcomes and freeze the promotion guard", async ({page}, info) => {
  const errors: string[] = [];
  page.on("console", msg => {if (msg.type() === "error") errors.push(msg.text());});
  page.on("pageerror", err => errors.push(err.message));
  await page.goto("/promotion");
  const comparison = page.getByRole("region", {name: "Equal-budget comparison"});
  await expect(comparison.getByRole("cell", {name: "WorldOS"})).toBeVisible();
  await expect(page.getByRole("region", {name: "Field support and confidence"}))
    .toContainText("55 evaluation observations");
  await expect(page.getByRole("region", {name: "Next experiment choice"}))
    .toContainText("Support candidate");
  await comparison.getByRole("slider").focus();
  await comparison.getByRole("slider").press("End");
  await expect(comparison.getByText("5 pairs", {exact: true})).toBeVisible();
  await page.getByText("Reveal full hardware outcomes and audited verdict").click();
  await expect(page.getByText(/joint failures/)).toBeVisible();
  await expect(page.locator('td a[href*="evaluation_sessions"]').first()).toBeVisible();
  await page.getByRole("link", {name: "Freeze a picking study"}).click();
  for (const [name, value] of Object.entries({
    "Study key": "paired-" + info.project.name + "-" + Date.now(),
    "Cell identifier": "test picking cell", "Gripper and configuration": "jaws",
    "Forecast source and revision": "E2E fixture", "Incumbent revision": "fixture-a",
    "Candidate revision": "fixture-b", "Objects, pose and reset instructions": "box upright",
    "Incumbent double-pick probability": ".1", "Candidate double-pick probability": ".4",
    "Estimated trial minutes including reset": "2",
  })) await page.getByLabel(name, {exact: true}).fill(value);
  await page.getByLabel("Freeze a release rule").check();
  await page.getByLabel("Allowed incumbent-only successes (optional)").fill("0");
  await page.getByRole("button", {name: "Freeze predictions"}).click();
  const guard = page.getByRole("region", {name: "Paired promotion evidence"});
  await expect(guard).toContainText("The limit is 0");
  await expect(guard).toContainText("box upright · unresolved");
  await page.getByRole("button", {name: "Save decision receipt"}).click();
  await expect(page.getByRole("link", {name: "Open immutable receipt"})).toBeVisible();
  expect(errors).toEqual([]);
});
