import { test, expect } from "@playwright/test";

test("inspect only the visible transfers", async ({page}) => {
  await page.goto("/");
  await expect(page.locator(".graph canvas").first()).toBeVisible();
  await expect(page.getByRole("button")).toHaveCount(6);
  await expect(page.getByText("T07")).toHaveCount(0);
  await page.getByRole("button", {name:/T05/}).click();
  await expect(page.locator("output")).toHaveText("T05 · A → B · ₹9,000 · 09:03 UTC");
  await page.getByRole("button", {name:/T06/}).click();
  await expect(page.locator("output")).toHaveText("T06 · B → C · ₹6,000 · 09:08 UTC");
});
