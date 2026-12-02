import { test, expect } from "@playwright/test";
test("freeze forecasts and pair an operator measurement", async ({
  page,
}, info) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  await page.goto("/picking");
  const replay = page.getByRole("region", { name: "RoboArena replay" });
  await expect(replay).toContainText("WorldOS chose bowl");
  await expect(replay).toContainText("plate had the largest observed success-rate gap");
  await replay.getByText("Audit the 53 matched sessions").click();
  await expect(replay.locator("li")).toHaveCount(53);
  for (const [label, value] of Object.entries({
    "Study key": "e2e-" + info.project.name + "-" + Date.now(),
    "Cell identifier": "test cell",
    "Gripper and configuration": "test gripper",
    "Forecast source and revision": "test fixture",
    "Incumbent revision": "test-a",
    "Candidate revision": "test-b",
    "Objects, pose and reset instructions": "test nested boxes",
    "Incumbent double-pick probability": ".3",
    "Candidate double-pick probability": ".1",
    "Estimated trial minutes including reset": "2",
  }))
    await page.getByLabel(label, { exact: true }).fill(value);
  await page.getByRole("button", { name: "Freeze predictions" }).click();
  await expect(
    page.getByRole("heading", { name: "Next physical trial" }),
  ).toBeVisible();
  await page
    .getByLabel("Physical run log or evidence reference")
    .fill("test-log-" + Date.now());
  await page.getByLabel("Operator", { exact: true }).fill("test fixture");
  const time = await page.evaluate(() => {
    const d = new Date();
    return new Date(d.getTime() - d.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, -1);
  });
  await page.getByLabel("Measurement time (local)").fill(time);
  await page.getByLabel("Items lifted").fill("2");
  await page.getByLabel("Cycle seconds").fill("4.1");
  await page.getByRole("button", { name: "Pair observation" }).click();
  await expect(
    page.getByText("Complete the matched pair", { exact: false }),
  ).toBeVisible();
  await expect(page.getByText("2 lifted", { exact: false })).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  expect(errors).toEqual([]);
});

test("open the public hardware comparison and freeze a replication", async ({
  page,
}, info) => {
  await page.goto("/picking");
  await expect(
    page.getByText("Retrospective published aggregates"),
  ).toBeVisible();
  await page
    .getByLabel("Replication study key")
    .fill("replica-" + info.project.name + "-" + Date.now());
  await page
    .getByRole("button", { name: "Freeze replication predictions" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Next physical trial" }),
  ).toBeVisible();
  await expect(page.getByLabel("Physical pick succeeded")).toBeVisible();
  await expect(page.getByText("Awaiting measurement")).toHaveCount(2);
});
