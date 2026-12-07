import { test, expect } from "@playwright/test";
import { createServer } from "node:http";

test("navigation exposes the paired promotion and pilot evidence views", async ({ page }) => {
  await page.goto("/app");
  await page.getByRole("link", { name: "Paired promotion" }).click();
  await expect(page.getByRole("heading", { name: "Paired policy promotion" })).toBeVisible();
  await page.getByRole("link", { name: "Pilot & field audit" }).click();
  await expect(page.getByRole("heading", { name: "Pilot and field audit" })).toBeVisible();
});

test("WorldOS v5 worker and Meaning Review views stay live and responsive", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", msg => { if (msg.type() === "error") errors.push(msg.text()); });
  page.on("pageerror", error => errors.push(error.message));
  const fits = async () => expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.goto("/workers");
  await expect(page.getByRole("heading", { name: "Federated worker mesh" })).toBeVisible();
  const localWorker = page.getByRole("row", { name: /World_On_Rails_Sim HEALTHY/ });
  await expect(localWorker).toBeVisible();
  await expect(localWorker.getByRole("cell").last()).toHaveText("UNKNOWN");
  await expect(page.getByText("Cost / 1,000 certified decisions", { exact: true })).toBeVisible();
  await expect(page.getByText("not representative site evidence", { exact: false })).toBeVisible();
  const routed = page.waitForResponse(r => r.url().endsWith("/workers/route") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Run probe through worker router" }).click();
  expect((await routed).status()).toBe(200);
  const history = page.waitForResponse(r => r.url().endsWith("/workers/routes?limit=100"));
  const metrics = page.waitForResponse(r => r.url().endsWith("/workers/route-metrics?limit=100"));
  await page.getByLabel("History window").selectOption("100");
  expect((await history).status()).toBe(200);
  const metricsResponse = await metrics;
  expect(await metricsResponse.json()).toMatchObject({ window_size: 100 });
  await expect(page.getByText("Route receipt", { exact: true })).toBeVisible();
  const receiptPanel = page.getByText("Route receipt", { exact: true }).locator("xpath=..");
  await expect(receiptPanel.locator("pre")).toContainText('"estimated_cost_usd": null');
  await expect(receiptPanel.locator("pre")).toContainText('"estimated_route_cost_usd": "UNKNOWN"');
  await fits();
  await page.getByRole("link", { name: "Meaning review" }).click();
  await expect(page.getByRole("heading", { name: "Human Meaning Review" })).toBeVisible();
  await expect(page.getByText("Review chain integrity: verified.", { exact: true })).toBeVisible();
  await expect(page.getByText("claims_allowed: false", { exact: false })).toBeVisible();
  await fits();
  expect(errors).toEqual([]);
});

test("worker cockpit registers only the operations supported by HTTP workers", async ({ page }) => {
  const workerId = `ui-http-worker-${crypto.randomUUID()}`;
  await page.goto("/workers");
  await expect(page.getByText("HTTP workers accept remote probes and rollouts only; action inference remains local.")).toBeVisible();
  await page.getByLabel("Worker ID").fill(workerId);
  const registration = page.waitForRequest(request => request.url().endsWith("/workers/register") && request.method() === "POST");
  await page.getByRole("button", { name: "Register and heartbeat" }).click();
  const body = (await registration).postDataJSON();
  expect(body.protocol_version).toBe(2);
  expect(body.operations).toEqual(["rollout", "probe"]);
  await expect(page.getByRole("row", { name: new RegExp(`${workerId} HEALTHY`) })).toBeVisible();
});

test("failed worker route shows summed attempt estimates and the first attempted rate", async ({ page }) => {
  const suffix = crypto.randomUUID();
  const workerId = `ui-failed-cost-${suffix}`;
  const backupWorkerId = `ui-failed-cost-backup-${suffix}`;
  const adapter = `ui-failed-cost-adapter-${suffix}`;
  const backend = "http://127.0.0.1:8099/api/v1";
  for (const [id, port, cost] of [[workerId, 1, 0.015], [backupWorkerId, 2, 0.03]] as const) {
    const registered = await page.request.post(`${backend}/workers/register`, { data: {
      protocol_version: 2,
      worker_id: id,
      adapter,
      revision: "r1",
      endpoint: `http://127.0.0.1:${port}`,
      hardware: "edge_gpu",
      operations: ["probe"],
      cost_usd_per_call: cost,
    } });
    expect(registered.status()).toBe(200);
    const heartbeat = await page.request.post(`${backend}/workers/${id}/heartbeat`, {
      data: { ready: true },
    });
    expect(heartbeat.status()).toBe(200);
  }
  const failedRoute = await page.request.post(`${backend}/workers/route`, { data: {
    operation: "probe",
    adapter,
    hardware: "edge_gpu",
    payload: {},
  } });
  expect(failedRoute.status()).toBe(502);

  await page.goto("/workers");
  const history = page.getByRole("heading", { name: "Recent route decisions" }).locator("xpath=..");
  const failedRow = history.getByRole("row").filter({ hasText: workerId });
  await expect(failedRow).toContainText(backupWorkerId);
  await expect(failedRow).toContainText("declared estimate $0.015");
  await expect(failedRow).toContainText("declared estimate $0.03");
  await expect(failedRow).toContainText("first attempted rate $0.015");
  await expect(failedRow).toContainText("$0.045");
  await expect(failedRow).not.toContainText("selected worker rate");
});

test("successful failover shows the selected rate and total attempted estimate", async ({ page }) => {
  const suffix = crypto.randomUUID();
  const primaryWorkerId = `ui-failover-primary-${suffix}`;
  const backupWorkerId = `ui-failover-backup-${suffix}`;
  const adapter = `ui-failover-adapter-${suffix}`;
  const backend = "http://127.0.0.1:8099/api/v1";
  const worker = createServer((request, response) => {
    let body = "";
    request.setEncoding("utf8");
    request.on("data", chunk => { body += chunk; });
    request.on("end", () => {
      const envelope = JSON.parse(body);
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(JSON.stringify({
        version: 2,
        request_id: envelope.request_id,
        revision: envelope.revision,
        result: { accepted: true },
      }));
    });
  });
  await new Promise<void>(resolve => worker.listen(0, "127.0.0.1", resolve));
  const address = worker.address();
  if (!address || typeof address === "string") throw new Error("Loopback worker did not bind a TCP port");

  try {
    for (const [id, endpoint, cost] of [
      [primaryWorkerId, "http://127.0.0.1:1", 0.015],
      [backupWorkerId, `http://127.0.0.1:${address.port}`, 0.03],
    ] as const) {
      const registered = await page.request.post(`${backend}/workers/register`, { data: {
        protocol_version: 2,
        worker_id: id,
        adapter,
        revision: "r1",
        endpoint,
        hardware: "edge_gpu",
        operations: ["probe"],
        cost_usd_per_call: cost,
      } });
      expect(registered.status()).toBe(200);
      const heartbeat = await page.request.post(`${backend}/workers/${id}/heartbeat`, {
        data: { ready: true },
      });
      expect(heartbeat.status()).toBe(200);
    }

    const routed = await page.request.post(`${backend}/workers/route`, { data: {
      operation: "probe",
      adapter,
      hardware: "edge_gpu",
      payload: {},
    } });
    expect(routed.status()).toBe(200);
    expect(await routed.json()).toMatchObject({
      attempted_workers: [primaryWorkerId, backupWorkerId],
      selected_worker: backupWorkerId,
      estimated_cost_usd: 0.03,
      estimated_route_cost_usd: 0.045,
      fallback_reason: "remote_worker_failover",
    });

    await page.goto("/workers");
    const history = page.getByRole("heading", { name: "Recent route decisions" }).locator("xpath=..");
    const recoveredRow = history.getByRole("row").filter({ hasText: primaryWorkerId });
    await expect(recoveredRow).toContainText(backupWorkerId);
    await expect(recoveredRow).toContainText("declared estimate $0.015");
    await expect(recoveredRow).toContainText("declared estimate $0.03");
    await expect(recoveredRow).toContainText("selected worker rate $0.03");
    await expect(recoveredRow).toContainText("$0.045");
  } finally {
    await new Promise<void>((resolve, reject) => worker.close(error => error ? reject(error) : resolve()));
  }
});

test("successful fallback keeps route and selected cost UNKNOWN when backup has no estimate", async ({ page }) => {
  const suffix = crypto.randomUUID();
  const primaryWorkerId = `ui-known-cost-primary-${suffix}`;
  const backupWorkerId = `ui-unknown-cost-backup-${suffix}`;
  const adapter = `ui-unknown-cost-adapter-${suffix}`;
  const backend = "http://127.0.0.1:8099/api/v1";
  const worker = createServer((request, response) => {
    let body = "";
    request.setEncoding("utf8");
    request.on("data", chunk => { body += chunk; });
    request.on("end", () => {
      const envelope = JSON.parse(body);
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(JSON.stringify({
        version: 2,
        request_id: envelope.request_id,
        revision: envelope.revision,
        result: { accepted: true },
      }));
    });
  });
  await new Promise<void>(resolve => worker.listen(0, "127.0.0.1", resolve));
  const address = worker.address();
  if (!address || typeof address === "string") throw new Error("Loopback worker did not bind a TCP port");

  try {
    for (const registration of [
      { id: primaryWorkerId, endpoint: "http://127.0.0.1:1", cost: 0.015 },
      { id: backupWorkerId, endpoint: `http://127.0.0.1:${address.port}`, cost: undefined },
    ]) {
      const registered = await page.request.post(`${backend}/workers/register`, { data: {
        protocol_version: 2,
        worker_id: registration.id,
        adapter,
        revision: "r1",
        endpoint: registration.endpoint,
        hardware: "edge_gpu",
        operations: ["probe"],
        ...(registration.cost === undefined ? {} : { cost_usd_per_call: registration.cost }),
      } });
      expect(registered.status()).toBe(200);
      const heartbeat = await page.request.post(`${backend}/workers/${registration.id}/heartbeat`, {
        data: { ready: true },
      });
      expect(heartbeat.status()).toBe(200);
    }

    const routed = await page.request.post(`${backend}/workers/route`, { data: {
      operation: "probe",
      adapter,
      hardware: "edge_gpu",
      payload: {},
    } });
    expect(routed.status()).toBe(200);
    expect(await routed.json()).toMatchObject({
      attempted_workers: [primaryWorkerId, backupWorkerId],
      selected_worker: backupWorkerId,
      estimated_cost_usd: null,
      estimated_route_cost_usd: "UNKNOWN",
      fallback_reason: "remote_worker_failover",
    });

    await page.goto("/workers");
    const history = page.getByRole("heading", { name: "Recent route decisions" }).locator("xpath=..");
    const recoveredRow = history.getByRole("row").filter({ hasText: primaryWorkerId });
    await expect(recoveredRow).toContainText(backupWorkerId);
    await expect(recoveredRow).toContainText("declared estimate $0.015");
    await expect(recoveredRow).toContainText("selected worker rate UNKNOWN");
    await expect(recoveredRow).toContainText("UNKNOWN", { timeout: 5000 });
  } finally {
    await new Promise<void>((resolve, reject) => worker.close(error => error ? reject(error) : resolve()));
  }
});

test("Meaning Review warns when receipt chain verification fails", async ({ page }) => {
  await page.route("**/api/v1/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/reviews/verify-chain")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ chain_valid: false, checked: [{ review_id: "tampered-review", valid: false }] }),
      });
    }
    if (path.endsWith("/papers")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ papers: [] }) });
    }
    if (path.endsWith("/reviews")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    }
    return route.continue();
  });
  await page.goto("/review");
  const warning = page.locator("p[role='alert']");
  await expect(warning).toContainText("Review chain integrity: failed.");
  await expect(warning).toContainText("Do not rely on these receipts until the chain is investigated.");
});

test("Meaning Review records qualification and conflict references as unverified", async ({ page }) => {
  const finding = { paper_id: "finding-review-1", title: "Pinned finding", summary: "Synthetic-only scope" };
  let submission: Record<string, unknown> | undefined;
  let reviewerHeader: string | undefined;
  await page.route("**/api/v1/**", async route => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/reviews/verify-chain")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ chain_valid: true, checked: [] }) });
    }
    if (url.pathname.endsWith("/papers")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ papers: [finding] }) });
    }
    if (url.pathname.endsWith("/reviews") && route.request().method() === "POST") {
      submission = route.request().postDataJSON();
      reviewerHeader = route.request().headers()["x-worldos-reviewer-token"];
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({
        review_id: "meaning_review_test", review_status: "draft_awaiting_meaning_review", claims_allowed: false,
        qualification_evidence_status: "OPERATOR_SUPPLIED_UNVERIFIED",
        conflict_check_evidence_status: "OPERATOR_SUPPLIED_CLEAR_UNVERIFIED",
      }) });
    }
    if (url.pathname.endsWith("/reviews")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    }
    return route.continue();
  });
  await page.goto("/review");
  await page.getByLabel("Reviewer identity", { exact: true }).fill("reviewer@example.org");
  await page.getByLabel("Reviewer identity-provider access token").fill("provider-issued-secret-token");
  await page.getByLabel("Qualification policy reference").fill("evidence://review/policy-v1");
  await page.getByLabel("Qualification policy SHA-256").fill("3".repeat(64));
  await page.getByLabel("Eligibility evidence reference").fill("evidence://review/eligibility");
  await page.getByLabel("Eligibility evidence SHA-256").fill("1".repeat(64));
  await page.getByLabel("Conflict-check evidence reference").fill("evidence://review/conflict");
  await page.getByLabel("Conflict-check SHA-256").fill("2".repeat(64));
  await page.getByLabel("Conflict check").selectOption("clear");
  await page.getByLabel("Rationale").fill("Reviewed the exact pinned wording.");
  await page.getByRole("button", { name: "Save review receipt" }).click();

  await expect.poll(() => submission).toMatchObject({
    qualification_policy_ref: "evidence://review/policy-v1",
    qualification_policy_sha256: "3".repeat(64),
    eligibility_evidence_sha256: "1".repeat(64),
    conflict_check_sha256: "2".repeat(64),
    conflict_status: "clear",
  });
  await expect.poll(() => reviewerHeader).toBe("Bearer provider-issued-secret-token");
  await expect(page.getByLabel("Reviewer identity-provider access token")).toHaveValue("");
  await expect(page.getByText("Qualification and conflict references are operator supplied.")).toBeVisible();
  await expect(page.getByText("All drafts remain")).toContainText("claims_allowed: false");
});

test("Meaning Review warns when receipt chain verification is unavailable", async ({ page }) => {
  await page.route("**/api/v1/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/reviews/verify-chain")) {
      return route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ detail: "unavailable" }) });
    }
    if (path.endsWith("/papers")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ papers: [] }) });
    }
    if (path.endsWith("/reviews")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    }
    return route.continue();
  });
  await page.goto("/review");
  const warning = page.locator("p[role='alert']");
  await expect(warning).toContainText("Review chain integrity: unavailable.");
  await expect(warning).toContainText("Verification is unavailable; do not rely on these receipts.");
});
