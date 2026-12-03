import { test, expect } from "@playwright/test";

test("autonomous world kernel cockpit executes blocked, unframed, and certified scenarios with chain verification", async ({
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

  async function runCyclePreset(buttonName: string) {
    const respPromise = page.waitForResponse(
      (r) =>
        r.url().endsWith("/kernel/cycle") && r.request().method() === "POST",
      { timeout: 30000 },
    );
    await page.getByRole("button", { name: buttonName, exact: true }).click();
    const resp = await respPromise;
    expect(resp.status(), await resp.text()).toBe(200);
  }

  await page.goto("/kernel");
  await expect(
    page.getByRole("heading", { name: "World Kernel Cockpit" }),
  ).toBeVisible();
  await fits();

  // 1. Blocked VAE + leak scenario -> BLOCKED & perception_shift
  await runCyclePreset("Run blocked VAE + leak scenario");
  await expect(page.getByTestId("kernel-passport-status")).toHaveText(
    "BLOCKED",
  );
  await expect(page.getByTestId("kernel-primary-fault")).toHaveText(
    "perception_shift",
  );
  await expect(page.getByTestId("kernel-chain-sha256")).toHaveText(
    /^[a-f0-9]{64}$/,
  );
  await fits();

  // 2. Unframed field scenario -> INSUFFICIENT_FIELD_SUPPORT & UNKNOWN
  await runCyclePreset("Run unframed field scenario");
  await expect(page.getByTestId("kernel-passport-status")).toHaveText(
    "INSUFFICIENT_FIELD_SUPPORT",
  );
  await expect(page.getByTestId("kernel-deployment-generalization")).toHaveText(
    "UNKNOWN",
  );
  await fits();

  // 3. Certified release scenario -> ISSUED & BOUNDED_TO_REGISTERED_FRAME + Verify chain integrity -> CHAIN_VERIFIED
  await runCyclePreset("Run certified release scenario");
  await expect(page.getByTestId("kernel-passport-status")).toHaveText("ISSUED");
  await expect(page.getByTestId("kernel-deployment-generalization")).toHaveText(
    "BOUNDED_TO_REGISTERED_FRAME",
  );
  await expect(
    page.getByRole("button", { name: "Download evidence bundle" }),
  ).toBeVisible();
  await fits();

  const verifyRespPromise = page.waitForResponse(
    (r) =>
      r.url().includes("/kernel/verify-chain/") &&
      r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page.getByRole("button", { name: "Verify chain integrity" }).click();
  const verifyResp = await verifyRespPromise;
  expect(verifyResp.status(), await verifyResp.text()).toBe(200);

  await expect(page.getByTestId("chain-verified-badge")).toHaveText(
    "CHAIN_VERIFIED",
  );
  await fits();

  expect(errors).toEqual([]);
});
