import { test, expect } from "@playwright/test";
import ledger from "../../../papers/findings-ledger.json";
test("five live views, safety intervention and persisted remediation", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  async function clickAndAwaitRun(button: string, endpoint: string) {
    const response = page.waitForResponse(
      (r) => r.url().endsWith(endpoint) && r.request().method() === "POST",
      { timeout: 45000 },
    );
    await page.getByRole("button", { name: button, exact: true }).click();
    const result = await response;
    expect(result.status(), await result.text()).toBe(200);
  }
  async function fits() {
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  }
  await page.goto("/");
  await expect(page.getByText(`${ledger.papers.length} findings`, { exact: false })).toBeVisible();
  await page.getByRole("searchbox").fill("fast-wam");
  await expect(page.getByText("1 finding", { exact: false })).toBeVisible();
  await expect(
    page.getByRole("cell", { name: "Fast-WAM", exact: true }),
  ).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "Counterfactual studio" }).click();
  await expect(page.getByText("Rollout completed")).toBeVisible();
  await page.getByLabel("Forcing mode").selectOption("teacher_forcing");
  await expect(page.getByText("Rollout completed")).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "Runtime monitor" }).click();
  await expect(page.getByText("Telemetry connected")).toBeVisible();
  await page.getByRole("button", { name: "Step runtime" }).click();
  await expect(
    page.getByText("NOMINAL_FAST_WAM", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Inject OOD" }).click();
  await expect(
    page.getByText("ASYNC_OOD_WARNING", { exact: true }),
  ).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "Executable sandbox" }).click();
  await expect(
    page.getByRole("button", { name: "Run dry-run", exact: true }),
  ).toBeEnabled({ timeout: 20000 });
  await clickAndAwaitRun("Run dry-run", "/sandbox/dry-run");
  await expect(
    page.getByText("First invariant violation at step 2"),
  ).toBeVisible();
  await page
    .getByLabel("Actual state from observation")
    .fill('{"admins":["ops-bot"],"locked":false}');
  await clickAndAwaitRun("Submit counterexample", "/sandbox/counterexample");
  await expect(page.getByText("Regression saved")).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "TruthBench", exact: true }).click();
  await clickAndAwaitRun("Run certification", "/truthbench/runs");
  await expect(
    page.getByText("Visual-proxy inversion.", { exact: true }),
  ).toBeVisible();
  await clickAndAwaitRun("Run closed-loop flywheel", "/flywheel/remediate");
  await expect(
    page.getByRole("heading", { name: "Regression verified" }),
  ).toBeVisible();
  await fits();
  expect(errors).toEqual([]);
});
