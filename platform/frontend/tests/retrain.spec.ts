import { test, expect } from "@playwright/test";

function isExpected409ConsoleError(text: string): boolean {
  return (
    text.includes("409") ||
    text.toLowerCase().includes("conflict") ||
    text.includes("exp027")
  );
}

test("drift-to-retraining compiler blocks leaked splits with 409 and compiles clean perception_shift recipe without overflow", async ({
  page,
}) => {
  const unexpectedErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error" && !isExpected409ConsoleError(msg.text())) {
      unexpectedErrors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => unexpectedErrors.push(err.message));

  async function fits() {
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  }

  await page.goto("/retrain");
  await expect(
    page.getByRole("heading", { name: "Drift-to-Retraining Recipe Compiler" }),
  ).toBeVisible();
  await fits();

  // 1. Trigger anti-leak guard with shared episode ep-001 -> expect HTTP 409 block
  const leakRespPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/retrain/compile") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", {
      name: "Test anti-leak guard (shared episode)",
      exact: true,
    })
    .click();
  const leakResp = await leakRespPromise;
  expect(leakResp.status()).toBe(409);

  await expect(page.getByTestId("retrain-leak-blocked")).toBeVisible();
  await expect(page.getByTestId("retrain-leak-blocked")).toContainText("exp027");
  await fits();

  // 2. Compile clean disjoint split -> expect HTTP 200 with 64-char sha256 & dinov2-small patch
  const compileRespPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/retrain/compile") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Compile retraining recipe", exact: true })
    .click();
  const compileResp = await compileRespPromise;
  expect(compileResp.status(), await compileResp.text()).toBe(200);

  await expect(page.getByTestId("retrain-sha256")).toHaveText(/^[0-9a-f]{64}$/);
  await expect(page.getByTestId("retrain-steps")).toHaveText("9600");
  await expect(page.getByTestId("retrain-config-patch")).toContainText(
    "facebook/dinov2-small",
  );
  await expect(
    page.getByRole("button", { name: "Download recipe JSON", exact: true }),
  ).toBeVisible();

  await fits();
  expect(unexpectedErrors).toEqual([]);
});
