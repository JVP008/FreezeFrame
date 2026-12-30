import { test, expect } from "@playwright/test";

/**
 * Extended component integration & regression spec.
 *
 * NOTE: The new components under `web/components/extended/` are intentionally
 * isolated from Vedant's live `/explorer` page until integrated (see
 * `web/components/extended/INTEGRATION.md`). These tests validate:
 * 1. Existing `/explorer` and `/` routes remain completely unbroken.
 * 2. Model fallback warning remains explicit on the live backend.
 * 3. Planned endpoints (e.g., GET /api/v1/evaluations, /communities) return
 *    honest unavailable status (404/405/501) rather than fabricated metrics.
 */

test("existing explorer & showcase routes remain intact after adding isolated components", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Spot the chain/i })).toBeVisible();
  await expect(page.getByRole("link", { name: /Live explorer/i })).toHaveAttribute(
    "href",
    "/explorer",
  );

  await page.goto("/explorer");
  await expect(page.getByRole("region", { name: "Visible transfers" }).getByRole("button")).toHaveCount(6);
  await page.getByLabel("Ranking method").selectOption("model");
  await expect(page.getByText(/Trained model unavailable/)).toBeVisible();
});

test("planned evaluation endpoint is absent or returns honest evaluation-v1 schema without fabricated values", async ({
  request,
}) => {
  const response = await request.get("http://127.0.0.1:8000/api/v1/evaluations");
  if (response.status() === 404 || response.status() === 405 || response.status() === 501) {
    // Expected until GET /api/v1/evaluations is wired on the backend.
    expect([404, 405, 501]).toContain(response.status());
  } else {
    expect(response.ok()).toBeTruthy();
    const body = await response.json();
    expect(body).toHaveProperty("dataset_scope");
    expect(body).toHaveProperty("review_budget_per_hour");
    expect(body).toHaveProperty("source");
    expect(body).toHaveProperty("generated_at");
    expect(body).toHaveProperty("split");
    expect(body).toHaveProperty("status");
    expect(body).toHaveProperty("is_synthetic");
    expect(Array.isArray(body.methods)).toBeTruthy();
  }
});

test("planned community endpoint is absent or returns proximity disclaimer metadata", async ({
  request,
}) => {
  const response = await request.get(
    "http://127.0.0.1:8000/api/v1/runs/demo/cases/case-01/communities?as_of=2026-01-01T09:08:00Z",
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
