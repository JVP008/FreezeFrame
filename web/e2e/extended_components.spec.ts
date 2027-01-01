import { test, expect } from "@playwright/test";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

/**
 * Extended component integration & regression spec for /explorer.
 *
 * Verifies:
 * 1. Existing showcase (/) and /explorer relay timeline remain intact.
 * 2. RankingStatusBanner and EvaluationComparisonTable render visibly on /explorer.
 * 3. GET /api/v1/evaluations MUST return HTTP 200 with honest evaluation-v1 metadata.
 * 4. Loading the prepared synthetic IBM sample via DatasetSourceSelector preserves
 *    original non-INR/cross-currency values (no fake INR conversion) and displays
 *    the honest unsupported-detector warning.
 * 5. Planned /communities endpoint remains honestly unavailable (404/405/501) or
 *    returns algorithm + disclaimer metadata when mounted.
 */

test("showcase and /explorer render intact with RankingStatusBanner and EvaluationComparisonTable", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Spot the chain/i })).toBeVisible();
  await expect(page.getByRole("link", { name: /Live explorer/i })).toHaveAttribute(
    "href",
    "/explorer",
  );

  await page.goto("/explorer");
  await expect(
    page.getByRole("region", { name: "Visible transfers" }).getByRole("button"),
  ).toHaveCount(6);

  // Expand technical details to inspect RankingStatusBanner and EvaluationComparisonTable.
  await page.getByText(/Advanced details · Ranking & graph breakdown/i).click();
  await expect(page.getByText(/Requested:/i)).toBeVisible();
  await page.getByLabel("Ranking method").selectOption("model");
  await expect(page.getByText(/Trained model unavailable/).first()).toBeVisible();
  await expect(page.getByText(/Fallback active/i)).toBeVisible();

  await page.getByText(/Advanced details · Data source & benchmark/i).click();
  const evalRegion = page.getByRole("region", { name: "Evaluation comparison" });
  await expect(evalRegion).toBeVisible();
  await expect(evalRegion.getByText(/Max 5 reviews\/hr/i)).toBeVisible();
  await expect(evalRegion.getByText(/Demo benchmark/i).first()).toBeVisible();
});

test("GET /api/v1/evaluations returns HTTP 200 with honest evaluation-v1 schema", async ({
  request,
}) => {
  const response = await request.get(`${API_BASE}/api/v1/evaluations`);
  expect(response.status()).toBe(200);
  const body = await response.json();
  expect(body).toHaveProperty("dataset_scope");
  expect(body).toHaveProperty("review_budget_per_hour");
  expect(body).toHaveProperty("source");
  expect(body).toHaveProperty("generated_at");
  expect(body).toHaveProperty("split");
  expect(body).toHaveProperty("status");
  expect(body.is_synthetic).toBe(true);
  expect(Array.isArray(body.methods)).toBeTruthy();
  expect(body.methods.length).toBeGreaterThan(0);
});

test("loading prepared synthetic IBM sample preserves original currencies and warns on non-INR detector", async ({
  page,
  request,
}) => {
  // Confirm allowlisted sample registry advertises ibm-hi-small-synthetic.
  const samplesRes = await request.get(`${API_BASE}/api/v1/samples`);
  expect(samplesRes.status()).toBe(200);
  const samplesBody = await samplesRes.json();
  const sampleList = Array.isArray(samplesBody) ? samplesBody : samplesBody.samples;
  expect(Array.isArray(sampleList)).toBeTruthy();
  const ibm = sampleList.find(
    (s: { id: string; available: boolean; is_synthetic: boolean }) =>
      s.id === "ibm-hi-small-synthetic",
  );
  expect(ibm).toBeTruthy();
  expect(ibm.available).toBe(true);
  expect(ibm.is_synthetic).toBe(true);

  await page.goto("/explorer");
  await page.getByText(/Advanced details · Data source & benchmark/i).click();
  const ibmRadio = page.locator('[data-source-id="ibm_hi_small"]');
  await expect(ibmRadio).toBeEnabled();
  await ibmRadio.click();

  const summary = page.getByRole("region", { name: "Loaded synthetic IBM sample summary" });
  await expect(summary).toBeVisible();
  await expect(summary.getByText(/^\d+ cross-currency$/i)).toBeVisible();
  await expect(summary.getByText(/US Dollar/i).first()).toBeVisible();
  await expect(summary.getByText(/Euro/i).first()).toBeVisible();
  await expect(summary.getByText(/Bitcoin/i).first()).toBeVisible();
  // Ensure no fake INR symbol appears inside the non-INR currency summary table.
  await expect(summary.locator("table")).not.toContainText("₹");
  // Ensure honest non-INR unsupported-detector warning is surfaced in the UI.
  await expect(
    page.getByText(/non-INR|unsupported|not analyzed|INR-only/i).first(),
  ).toBeVisible();
});

test("planned community endpoint is absent or returns proximity disclaimer metadata", async ({
  request,
}) => {
  const response = await request.get(
    `${API_BASE}/api/v1/runs/demo/cases/case-01/communities?as_of=2026-01-01T09:08:00Z`,
  );
  if (response.status() === 404 || response.status() === 405 || response.status() === 501) {
    expect([404, 405, 501]).toContain(response.status());
  } else {
    expect(response.ok()).toBeTruthy();
    const body = await response.json();
    expect(body).toHaveProperty("members");
    expect(Array.isArray(body.members)).toBeTruthy();
    expect(body).toHaveProperty("algorithm");
    expect(typeof body.disclaimer).toBe("string");
    expect(body.disclaimer.length).toBeGreaterThan(0);
  }
});
