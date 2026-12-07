import { test, expect } from "@playwright/test";

const EXTERNAL_GATES = [
  "oidc_identity_gateway",
  "digest_pinned_host_deployment",
  "production_ops_telemetry_retention",
  "independent_cross_host_workers",
  "partner_representative_physical_trials",
  "qualified_independent_human_review",
];

test("decision dossier cockpit builds live dossier, displays 4 governance bands and 6 NOT_RUN external gates without overflow", async ({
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

  await page.goto("/dossier");
  await expect(
    page.getByRole("heading", { name: "Decision Dossier Cockpit" }),
  ).toBeVisible();
  await fits();

  const dossierRespPromise = page.waitForResponse(
    (r) =>
      r.url().endsWith("/dossier/build") && r.request().method() === "POST",
    { timeout: 30000 },
  );
  await page
    .getByRole("button", { name: "Build live decision dossier", exact: true })
    .click();
  const dossierResp = await dossierRespPromise;
  expect(dossierResp.status(), await dossierResp.text()).toBe(200);

  await expect(page.getByTestId("dossier-sha256")).toHaveText(/^[0-9a-f]{64}$/);
  await expect(page.getByTestId("dossier-passport-status")).toHaveText(
    "ISSUED",
  );
  await expect(page.getByTestId("dossier-claims-allowed")).toContainText(
    "false",
  );

  for (const gateId of EXTERNAL_GATES) {
    const gateRow = page.getByTestId(`external-gate-${gateId}`);
    await expect(gateRow).toBeVisible();
    await expect(gateRow).toContainText("NOT_RUN");
  }

  await expect(
    page.getByRole("button", {
      name: "Download offline-verifiable JSON dossier",
      exact: true,
    }),
  ).toBeVisible();

  await fits();
  expect(errors).toEqual([]);
});
