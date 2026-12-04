import { test, expect } from "@playwright/test";

test("multi-site fleet rollout enforces zero-trust passport gate, promotes canary, and auto-rolls back drifting site", async ({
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

  await page.goto("/fleet");
  await fits();

  // 1. Blocked passport is rejected by the zero-trust fleet gate (HTTP 409)
  await page.getByRole("button", { name: "Test zero-trust blocked gate" }).click();
  await expect(page.getByTestId("fleet-gate-rejection")).toBeVisible({
    timeout: 15000,
  });
  await expect(page.getByTestId("fleet-gate-rejection")).toContainText("BLOCKED");

  // 2. Certified passport launches progressive rollout at SHADOW
  await page
    .getByRole("button", { name: "Launch certified fleet rollout" })
    .click();
  await expect(page.getByTestId("fleet-status")).toHaveText("ACTIVE", {
    timeout: 15000,
  });
  await expect(page.getByTestId("fleet-stage")).toHaveText("SHADOW");
  await expect(page.getByTestId("fleet-event-integrity")).toContainText(
    "VERIFIED",
  );
  await expect(page.getByTestId("fleet-event-integrity")).toContainText(
    "1 immutable events verified",
  );
  await fits();

  // 3. Promote SHADOW -> CANARY_10
  await page.getByRole("button", { name: "Promote next stage" }).click();
  await expect(page.getByTestId("fleet-stage")).toHaveText("CANARY_10");

  // 4. Inject Site B dynamics shift & latency breach -> automatic rollback + acquisition recipe
  await page
    .getByRole("button", { name: "Inject Site B drift & latency breach" })
    .click();
  await expect(page.getByTestId("fleet-status")).toHaveText("HALTED_ROLLBACK");
  await expect(page.getByTestId("site-row-external_warehouse_b")).toContainText(
    "ROLLED_BACK",
  );
  await expect(page.getByTestId("fleet-auto-acquisition")).toBeVisible();
  await expect(page.getByTestId("fleet-auto-acquisition")).toContainText(
    "external_warehouse_b",
  );
  await expect(page.getByTestId("fleet-event-integrity")).toContainText(
    "3 immutable events verified",
  );
  await expect(page.getByRole("heading", { name: "Re-certify and resume external_warehouse_b" })).toBeVisible();
  await expect(page.getByLabel("Sealed physical certificate ID")).toBeVisible();
  await fits();

  // Note: the intentional 409 from Test zero-trust blocked gate logs a browser resource error;
  // assert no unexpected pageerrors or non-409 console errors occurred.
  const unexpected = errors.filter((e) => !e.includes("409"));
  expect(unexpected).toEqual([]);
});
