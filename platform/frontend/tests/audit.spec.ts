import { test, expect } from "@playwright/test";

test("audit ledger appends governance event, verifies intact chain, detects 1-byte tamper, and fits desktop and mobile without errors", async ({
  page,
}) => {
  const unexpectedErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") {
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

  const initialChainPromise = page.waitForResponse(
    (r) => r.url().includes("/audit/chain") && r.request().method() === "GET",
    { timeout: 30000 },
  );
  await page.goto("/audit");
  const initialChainResp = await initialChainPromise;
  expect(initialChainResp.status(), await initialChainResp.text()).toBe(200);

  await expect(
    page.getByRole("heading", { name: "Tamper-evident audit ledger" }),
  ).toBeVisible();
  await expect(page.getByTestId("audit-integrity")).toContainText("INTACT");
  await fits();

  // 1. Append a governance event and verify chain head SHA-256 + entry count >= 1
  const appendRespPromise = page.waitForResponse(
    (r) => r.url().endsWith("/audit/append") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  const refreshedChainPromise = page.waitForResponse(
    (r) => r.url().includes("/audit/chain") && r.request().method() === "GET",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Append audit event", exact: true })
    .click();
  const appendResp = await appendRespPromise;
  expect(appendResp.status(), await appendResp.text()).toBe(200);
  const refreshedChainResp = await refreshedChainPromise;
  expect(refreshedChainResp.status(), await refreshedChainResp.text()).toBe(
    200,
  );

  await expect(page.getByTestId("audit-head-hash")).toHaveText(
    /^[0-9a-f]{64}$/,
  );
  const countText = (await page.getByTestId("audit-count").textContent()) ?? "";
  expect(Number(countText.trim())).toBeGreaterThanOrEqual(1);
  expect(
    await page.getByTestId("audit-entries").locator("tbody tr").count(),
  ).toBeGreaterThanOrEqual(1);
  await fits();

  // 2. Verify intact chain -> expect VALID / INTACT
  const verifyRespPromise = page.waitForResponse(
    (r) => r.url().endsWith("/audit/verify") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Verify intact chain", exact: true })
    .click();
  const verifyResp = await verifyRespPromise;
  expect(verifyResp.status(), await verifyResp.text()).toBe(200);

  const verifyResult = page.getByTestId("audit-verify-result");
  await expect(verifyResult).toBeVisible();
  await expect(verifyResult).toContainText(/INTACT/i);
  await expect(verifyResult).toContainText(/VALID/i);
  await fits();

  // 3. Simulate 1-byte tamper -> expect TAMPERED rejection alert with first_broken_seq
  const tamperRespPromise = page.waitForResponse(
    (r) => r.url().endsWith("/audit/verify") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Simulate 1-byte tamper", exact: true })
    .click();
  const tamperResp = await tamperRespPromise;
  expect(tamperResp.status(), await tamperResp.text()).toBe(200);

  const tamperAlert = page.getByTestId("audit-tamper-alert");
  await expect(tamperAlert).toBeVisible();
  await expect(tamperAlert).toContainText(/TAMPERED/i);
  await expect(tamperAlert).toContainText(/mismatch|broken/i);
  await expect(tamperAlert).toContainText("first_broken_seq: 1");
  await fits();

  // 4. Verify zero horizontal overflow on mobile viewport
  await page.setViewportSize({ width: 390, height: 844 });
  await fits();

  expect(unexpectedErrors).toEqual([]);
});
