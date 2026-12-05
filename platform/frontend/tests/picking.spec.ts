import { test, expect, type Page } from "@playwright/test";
async function submit(page: Page, button: string, endpoint: string) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.request().method() === "POST" && new URL(r.url()).pathname.endsWith(endpoint)),
    page.getByRole("button", { name: button, exact: true }).click(),
  ]);
  expect(response.status(), await response.text()).toBe(200);
}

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
  const benchmark = page.getByRole("region", { name: "Release benchmark" });
  await benchmark.getByLabel("Matched-pair budget per checklist").fill("5");
  await expect(benchmark.getByRole("cell", { name: "6 of 6", exact: true })).toHaveCount(3);
  await benchmark.getByLabel("Evaluation cohort").selectOption("All separate sites");
  await expect(benchmark.getByRole("cell", { name: "9 of 9", exact: true })).toHaveCount(3);
  await benchmark.getByLabel("Evaluation cohort").selectOption("stanford");
  await expect(benchmark.getByRole("cell", { name: "2 of 2", exact: true })).toHaveCount(3);
  await page.getByLabel("Freeze a release rule").check();
  await submit(page, "Freeze predictions", "/picking/studies");
  await expect(page.getByRole("heading", { name: "Checklist decision · PENDING" })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Next physical trial" }),
  ).toBeVisible();
  await page
    .getByLabel("Physical run log or evidence reference")
    .fill("test-log-" + Date.now());
  await page.getByLabel("Operator", { exact: true }).fill("test fixture");
  const time = await page.evaluate(() => {
    const d = new Date();
    const input = document.createElement("input");
    input.type = "datetime-local";
    input.value = new Date(d.getTime() - d.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, -1);
    return input.value;
  });
  await page.getByLabel("Measurement time (local)").fill(time);
  await page.getByLabel("Items lifted").fill("2");
  await page.getByLabel("Cycle seconds").fill("4.1");
  await submit(page, "Pair observation", "/observation");
  await expect(
    page.getByRole("region", { name: "Release decision" }).getByText(/estimated 2 minutes/),
  ).toBeVisible();
  await submit(page, "Save decision receipt", "/decision");
  await expect(page.getByRole("link", {name: "Open immutable receipt"})).toBeVisible();
  await expect(page.getByRole("link", {name: "Inspect measured failures in TruthBench"})).toBeVisible();
  await expect(page.getByText("2 lifted", { exact: false })).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  expect(errors).toEqual([]);
});

test("record an explicit terminal disposition for an assigned trial", async ({page}, info) => {
  await page.goto("/picking");
  for (const [label, value] of Object.entries({
    "Study key": "disposition-" + info.project.name + "-" + Date.now(),
    "Cell identifier": "disposition test cell",
    "Gripper and configuration": "test gripper",
    "Forecast source and revision": "test fixture",
    "Incumbent revision": "disposition-a",
    "Candidate revision": "disposition-b",
    "Objects, pose and reset instructions": "one carton",
    "Incumbent double-pick probability": ".2",
    "Candidate double-pick probability": ".1",
    "Estimated trial minutes including reset": "1",
  })) await page.getByLabel(label, {exact: true}).fill(value);
  await submit(page, "Freeze predictions", "/picking/studies");
  await page.getByText("Record a terminal disposition", {exact: true}).click();
  await page.getByRole("combobox", {name: "Status"}).selectOption("ABORTED");
  await page.getByLabel("Disposition reason", {exact: true}).fill("Safety stop before complete measurement");
  await page.getByLabel("Disposition operator", {exact: true}).fill("test fixture");
  const time = await page.evaluate(() => {
    const d = new Date();
    const input = document.createElement("input");
    input.type = "datetime-local";
    input.value = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, -1);
    return input.value;
  });
  await page.getByLabel("Disposition time (local)", {exact: true}).fill(time);
  await submit(page, "Save terminal disposition", "/disposition");
  await expect(page.getByRole("cell", {name: /ABORTED · Safety stop/})).toBeVisible();
});

test("replay a published physical failure in TruthBench", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("console", m => {if (m.type() === "error") errors.push(m.text());});
  await page.goto("/truthbench");
  const panel = page.getByRole("region", {name: "Physical failure replay"});
  const response = page.waitForResponse(r => r.request().method() === "POST" && r.url().includes("/flywheel/picking/"));
  await panel.getByRole("button", {name: "Replay physical case"}).click();
  expect((await response).status()).toBe(200);
  await expect(panel.getByRole("heading", {name: "Measured failure reproduced"})).toBeVisible();
  await expect(panel.getByRole("link", {name: "Open linked evidence"})).toBeVisible();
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
  await submit(page, "Freeze replication predictions", "/reference/replicate");
  await expect(
    page.getByRole("heading", { name: "Next physical trial" }),
  ).toBeVisible();
  await expect(page.getByLabel("Physical pick succeeded")).toBeVisible();
  await expect(page.getByText("Awaiting measurement")).toHaveCount(2);
});
