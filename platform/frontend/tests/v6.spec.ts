import { test, expect } from "@playwright/test";

const PREFLIGHT_CHECKS = [
  "oidc_identity",
  "digest_pinned_images",
  "telemetry_retention",
  "cross_host_workers",
  "partner_sampling_frame",
];

test("multi-model Pareto arena compares adapters, surfaces proxy inversion and Pareto frontier without overflow", async ({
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

  await page.goto("/arena");
  await expect(
    page.getByRole("heading", { name: "Multi-Model Pareto Arena" }),
  ).toBeVisible();
  await fits();

  const arenaRespPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/arena/compare") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Run Pareto comparison", exact: true })
    .click();
  const arenaResp = await arenaRespPromise;
  expect(arenaResp.status(), await arenaResp.text()).toBe(200);

  await expect(page.getByTestId("arena-pareto-count")).toBeVisible();
  await expect(page.getByTestId("arena-proxy-inversion")).toContainText(
    "DETECTED",
  );
  await expect(page.getByTestId("arena-row-Latent_JEPA_Planner")).toContainText(
    "PARETO",
  );
  await expect(page.getByTestId("arena-row-Hybrid_3D_WAM")).toContainText(
    "PARETO",
  );
  await expect(page.getByTestId("arena-row-Cosmo_Small_WAM")).toBeVisible();

  await fits();
  expect(errors).toEqual([]);
});

test("operator onboarding preflight validates example inputs and keeps external gates NOT_RUN without overflow", async ({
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

  await page.goto("/onboarding");
  await expect(
    page.getByRole("heading", {
      name: "Operator Production Preflight Cockpit",
    }),
  ).toBeVisible();
  await fits();

  await page
    .getByRole("button", { name: "Fill valid example inputs", exact: true })
    .click();

  const preflightRespPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/onboarding/preflight") &&
      r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Run production preflight", exact: true })
    .click();
  const preflightResp = await preflightRespPromise;
  expect(preflightResp.status(), await preflightResp.text()).toBe(200);

  await expect(page.getByTestId("onboarding-status")).toHaveText(
    "READY_FOR_OPERATOR_EXECUTION",
  );
  await expect(page.getByTestId("onboarding-external-status")).toHaveText(
    "NOT_RUN",
  );

  for (const checkId of PREFLIGHT_CHECKS) {
    await expect(page.getByTestId(`preflight-check-${checkId}`)).toBeVisible();
  }

  await fits();
  expect(errors).toEqual([]);
});
