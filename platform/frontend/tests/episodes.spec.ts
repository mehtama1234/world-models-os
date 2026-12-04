import { expect, test } from "@playwright/test";

test("register metadata-only episode and surface its unverified evidence status", async ({ page }) => {
  const unique = Date.now();
  const episodeId = `browser-episode-${unique}`;
  const sourceHash = "a".repeat(48) + unique.toString(16).padStart(16, "0");
  await page.goto("/episodes");
  await expect(page.getByRole("heading", {name: "Register an episode manifest"})).toBeVisible();

  const values: Record<string, string> = {
    "Site ID": "browser-site",
    "Task family": "bin-picking",
    "Episode ID": episodeId,
    "Source episode SHA-256": sourceHash,
    "Physical run reference": `browser-run-${unique}`,
    "Policy revision": "policy-browser-r1",
    "Setup ID": "cell-browser-1",
    "Sampling frame reference": `frame-browser-${unique}`,
    "Consent record reference": "consent-browser-1",
    "Privacy review reference": "privacy-browser-1",
    "Retention policy reference": "retention-browser-1",
  };
  for (const [label, value] of Object.entries(values)) {
    await page.getByLabel(label, {exact: true}).fill(value);
  }
  await page.getByLabel("Recorded at", {exact: true}).fill("2026-12-04T09:30");
  const responseWait = page.waitForResponse(response =>
    response.request().method() === "POST" && response.url().endsWith("/episodes"),
  );
  await page.getByRole("button", {name: "Register metadata manifest"}).click();
  const response = await responseWait;
  expect(response.ok()).toBeTruthy();
  const receipt = await response.json();
  await expect(page.getByTestId("episode-manifest-id")).toHaveText(receipt.episode_manifest_id);
  await expect(page.getByText("OPERATOR_SUPPLIED_UNVERIFIED")).toBeVisible();
  await expect(page.getByText("NOT_ESTABLISHED_BY_MANIFEST")).toBeVisible();
  await expect(page.getByText("Raw media accepted: false.")).toBeVisible();
});
