import { expect, test } from "@playwright/test";

test("comparison follows the loaded sample and clears custom metrics for IBM", async ({ page }) => {
  await page.goto("/explorer");
  await page.getByText(/Advanced details · Data source & benchmark/i).click();
  const panel = page.getByRole("region", { name: "Evaluation comparison" });
  await expect(panel).toContainText("Case ranking benchmark");
  await page.locator('[data-source-id="ibm_hi_small"]').click();
  await expect(page.getByRole("region", { name: "Loaded synthetic IBM sample summary" })).toBeVisible();
  await expect(panel).toContainText("IBM coverage benchmark");
  await expect(panel).not.toContainText("Unique ring coverage");
  await page.locator('[data-source-id="sample_relay"]').click();
  await expect(panel).toContainText("Case ranking benchmark");
  await expect(panel).not.toContainText("IBM coverage benchmark");
});


test("a report for the wrong dataset never supplies the comparison", async ({ page }) => {
  await page.route("**/api/v1/evaluations?*", async (route) => {
    const url = new URL(route.request().url());
    url.searchParams.set("dataset_scope", "ibm_transfer_coverage");
    await route.fulfill({ response: await route.fetch({ url: url.toString() }) });
  });
  await page.goto("/explorer");
  await page.getByText(/Advanced details · Data source & benchmark/i).click();
  const panel = page.getByRole("region", { name: "Evaluation comparison" });
  await expect(panel).toContainText("The report belongs to a different dataset");
  await expect(panel.getByRole("table")).toHaveCount(0);
});
