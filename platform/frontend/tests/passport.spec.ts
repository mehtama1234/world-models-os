import { test, expect } from "@playwright/test";

test("issue release passport preserving UNKNOWN without field frame and ISSUED when registered", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (err) => errors.push(err.message));

  async function fits() {
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  }

  await page.goto("/passport");
  await expect(
    page.getByRole("heading", { name: "Physical release passport" }),
  ).toBeVisible();
  await fits();

  // Default state has field frame unchecked -> must emit INSUFFICIENT_FIELD_SUPPORT & UNKNOWN
  const fieldFrameCheckbox = page.getByLabel(
    "Registered deployment field frame",
  );
  await expect(fieldFrameCheckbox).not.toBeChecked();

  const firstResp = page.waitForResponse(
    (r) =>
      r.url().endsWith("/passport/issue") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page.getByRole("button", { name: "Issue release passport" }).click();
  expect((await firstResp).status()).toBe(200);

  await expect(page.getByTestId("passport-status-badge")).toHaveText(
    "INSUFFICIENT_FIELD_SUPPORT",
  );
  await expect(page.getByTestId("deployment-generalization")).toHaveText(
    "UNKNOWN",
  );
  await expect(page.getByTestId("passport-sha256")).toHaveText(/^[a-f0-9]{64}$/);
  await expect(page.getByText("DECLARED_ONLY_NOT_PHYSICALLY_VERIFIED")).toBeVisible();
  await expect(page.getByText("local-demo-site / pick-and-place")).toBeVisible();
  await fits();

  // Check registered field frame -> must emit ISSUED & BOUNDED_TO_REGISTERED_FRAME
  await fieldFrameCheckbox.check();
  await expect(fieldFrameCheckbox).toBeChecked();

  const secondResp = page.waitForResponse(
    (r) =>
      r.url().endsWith("/passport/issue") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page.getByRole("button", { name: "Issue release passport" }).click();
  expect((await secondResp).status()).toBe(200);

  await expect(page.getByTestId("passport-status-badge")).toHaveText("ISSUED");
  await expect(page.getByTestId("deployment-generalization")).toHaveText(
    "BOUNDED_TO_REGISTERED_FRAME",
  );
  await expect(
    page.getByRole("button", { name: "Download JSON receipt" }),
  ).toBeVisible();
  await fits();

  expect(errors).toEqual([]);
});
