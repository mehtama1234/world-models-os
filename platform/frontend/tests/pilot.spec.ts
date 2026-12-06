import { test, expect } from "@playwright/test";

test("freeze a comparison, open its assigned trial and seal the field audit", async ({page, request}, info) => {
  const errors: string[] = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("console", m => { if (m.type() === "error") errors.push(m.text()); });
  const key = "acceptance-" + info.project.name + "-" + Date.now();
  const path = "/api/v1/picking";
  const template = await request.post(path + "/studies", {data: {
    study_key: key, cell: "test cell", gripper: "test gripper", incumbent: "test-a", candidate: "test-b",
    forecast_source: "browser fixture", release_rule: {allowed_failed_pairs: 0},
    conditions: [{setup: "test bin", incumbent_probability: .1, candidate_probability: .2, minutes_per_trial: 1}],
  }});
  expect(template.ok()).toBeTruthy();
  await page.goto("/pilot");
  for (const [label, value] of Object.entries({
    "Pilot key": key, "Partner agreement reference": "browser fixture",
    "Physical site ID (for manifest binding)": "browser-site", "Task family (for manifest binding)": "bin-picking",
    "Consent record reference": "consent fixture", "Privacy review reference": "privacy fixture",
    "Retention policy reference": "retention fixture", "Production sampling frame source": "test frame",
    "Maximum field failure rate (%)": "20", "Agreed missed-regression tolerance (%)": "1",
    "Minimum physical-hours reduction target (%)": "30",
    "Matched pairs per arm per batch": "1", "Physical seconds per arm per batch": "120",
    "Default audit picks per batch": "1", "Production run IDs, one per line": key,
  })) await page.getByLabel(label, {exact: true}).fill(value);
  await page.getByLabel("Physical site ID for this batch (optional override)", {exact: true}).fill("batch-site");
  await page.getByLabel("Task family for this batch (optional override)", {exact: true}).fill("shelf-picking");
  await page.getByLabel("Audit picks for this batch (optional override)", {exact: true}).fill("1");
  await page.getByLabel("Frozen study template").selectOption({label: key});
  const create = page.waitForResponse(r => r.request().method() === "POST" && r.url().endsWith("/picking/pilots"));
  await page.getByRole("button", {name: "Freeze pilot"}).click();
  const response = await create;
  expect(response.ok()).toBeTruthy();
  const pilot = await response.json();
  expect(pilot.hours_reduction_target).toBe(0.3);
  expect(pilot.protocol.hours_reduction_target).toBe(0.3);
  expect(pilot.jobs[0].sample_size).toBe(1);
  expect(pilot.jobs[0].site).toBe("batch-site");
  expect(pilot.jobs[0].task_family).toBe("shelf-picking");
  await expect(page.getByText(/insufficient evidence/i)).toBeVisible();
  await expect(page.getByRole("list", {name: "Baseline eligibility"})
    .getByText(/Checklist: WorldOS miss rate unknown; baseline miss rate unknown; comparison not yet assessable/)).toBeVisible();
  const strata = page.getByRole("table", {name: "Miss tolerance by frozen site and task family"});
  await expect(strata.getByRole("cell", {name: "batch-site", exact: true})).toHaveCount(2);
  await expect(strata.getByRole("cell", {name: "shelf-picking", exact: true})).toHaveCount(2);
  await expect(strata.getByRole("cell", {name: "Unknown", exact: true})).toHaveCount(6);
  await page.getByRole("listitem").getByRole("link", {name: "WorldOS", exact: true}).click();
  await expect(page.getByText(/Pilot arm WorldOS/)).toBeVisible();
  await expect(page.getByLabel("Reset seconds")).toHaveAttribute("required", "");
  for (const study of Object.values<string>(pilot.jobs[0].arms)) {
    const arm = path + "/studies/" + study;
    let board = await (await request.get(arm)).json();
    while (board.next_trial) {
      const trial = board.next_trial.trial_id;
      const obs = await request.post(arm + "/trials/" + trial + "/observation", {data: {
        operator: "browser fixture", physical_run_ref: key + "-" + trial, measured_at: new Date().toISOString(),
        items_lifted: 1, cycle_seconds: 2, reset_seconds: 1, intervened: false,
      }});
      expect(obs.status(), await obs.text()).toBe(200);
      board = await obs.json();
    }
  }
  await page.goto("/pilot");
  await page.getByLabel("Saved pilot").selectOption(pilot.pilot_id);
  await page.getByLabel("Field operator", {exact: true}).fill("browser fixture");
  const when = await page.evaluate(() => {
    const now = new Date();
    const input = document.createElement("input");
    input.type = "datetime-local";
    input.value = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, -1);
    return input.value;
  });
  await page.getByLabel("Field measurement time (local)").fill(when);
  await page.getByLabel("Field cycle seconds").fill("2");
  await page.getByLabel("Field items lifted").fill("1");
  await page.getByRole("button", {name: "Record field outcome"}).click();
  await expect(page.getByText(/Field verdict RELEASE/)).toBeVisible();
  await page.getByRole("button", {name: "Seal pilot report"}).click();
  const receipt = page.getByRole("link", {name: "Open sealed pilot report"});
  await expect(receipt).toBeVisible();
  const record = await (await request.get((await receipt.getAttribute("href"))!)).json();
  expect(record.target_status).toBe("INSUFFICIENT_EVIDENCE");
  expect(record.scores.WorldOS.miss_denominator).toBe(0);
  expect(errors).toEqual([]);
});
