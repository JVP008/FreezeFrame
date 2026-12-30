import { test, expect } from "@playwright/test";

test("inspect only the visible transfers", async ({ page }) => {
  await page.goto("/explorer");
  await expect(page.locator(".graph canvas").first()).toBeVisible();
  const ledger = page.getByRole("region", { name: "Visible transfers" });
  await expect(ledger.getByRole("button")).toHaveCount(
    6,
  );
  await expect(page.getByText("T07")).toHaveCount(0);
  await ledger.getByRole("button", { name: /T05/ }).click();
  await expect(page.locator("output")).toHaveText("T05 · A → B · ₹9,000 · 09:03 UTC");
  await ledger.getByRole("button", { name: /T06/ }).click();
  await expect(page.locator("output")).toHaveText("T06 · B → C · ₹6,000 · 09:08 UTC");
});

test("static showcase renders and toggles theme", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Spot the chain/i })).toBeVisible();
  await expect(page.getByRole("link", { name: /Live explorer/i })).toHaveAttribute("href", "/explorer");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.getByRole("button", { name: /switch to dark mode/i }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: /switch to light mode/i }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});
