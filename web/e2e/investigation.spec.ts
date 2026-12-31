import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";

test("rewind isolates later evidence, decisions and report downloads", async ({ page }) => {
  await page.goto("/explorer");
  const rows = page.getByRole("region", { name: "Visible transfers" });
  await expect(rows.getByRole("button")).toHaveCount(6);
  const forward = page.getByRole("button", { name: "Step forward" });
  const back = page.getByRole("button", { name: "Step back" });
  await forward.click();
  await forward.click();
  await expect(rows.getByRole("button", { name: /T07/ })).toBeVisible();
  await page.getByRole("button", { name: "Review case" }).click();
  await page.getByLabel("Decision").selectOption("Needs context");
  await page.getByLabel("Reason").fill("Verify the return transfer against invoices.");
  await page.getByRole("button", { name: "Save review" }).click();
  await expect(page.getByText("Saved · Needs context")).toBeVisible();
  async function download() {
    const file = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export JSON" }).click();
    return JSON.parse(await readFile(await (await file).path(), "utf8"));
  }
  const later = await download();
  expect(later.review.decision).toBe("Needs context");
  expect(later.case.later_evidence_ids).toContain("T07");
  await back.click();
  await back.click();
  await expect(rows.getByRole("button")).toHaveCount(6);
  await expect(page.getByText("Saved · Needs context")).toHaveCount(0);
  const earlier = await download();
  expect(earlier.review).toBeNull();
  expect(earlier.case.case_id).toBe(later.case.case_id);
  expect(JSON.stringify(earlier)).not.toContain("T07");
  await page.getByRole("slider", { name: "Evidence timeline" }).press("Home");
  await expect(page.getByText("Nothing flagged at this time")).toBeVisible();
});

test("a real CSV can be opened and a bad upload preserves the case", async ({ page }) => {
  await page.goto("/explorer");
  const input = page.getByLabel("Transaction CSV");
  await expect(page.getByText("Demo data").first()).toBeVisible();
  await input.setInputFiles("../contracts/transfers.csv");
  await expect(page.getByText("transfers.csv", { exact: true })).toBeVisible();
  await expect(page.locator(".ledger-row")).toHaveCount(8);
  await input.setInputFiles({
    name: "invalid.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("a,b\n1,2"),
  });
  await expect(page.getByRole("alert").filter({ hasText: "unchanged" })).toContainText("unchanged");
  await expect(page.locator(".ledger-row")).toHaveCount(8);
  await page.getByLabel("Ranking method").selectOption("model");
  await expect(page.getByText(/Trained model unavailable/).first()).toBeVisible();
});

test("merchant control becomes a false alert with the seller payout", async ({ page }) => {
  await page.goto("/explorer");
  await page.getByRole("button", { name: "Merchant check" }).click();
  await expect(page.getByText("No alert")).toBeVisible();
  await page.getByRole("switch").click();
  await expect(page.getByText("1 flagged")).toHaveCount(2);
});

test("hold simulation uses independent histories and supports reset", async ({ page }) => {
  await page.goto("/explorer");
  await page.getByRole("button", { name: "Hold simulator" }).click();
  const cards = page.locator(".scenario");
  await expect(cards.last()).toContainText("₹2,500");
  await page.getByLabel(/T06 · B/).fill("7200");
  await expect(cards.last()).toContainText("₹1,500");
  await expect(cards.first()).toContainText("₹7,500");
  await page.getByLabel(/Later hold/).selectOption("09:08");
  await expect(cards.last()).toContainText("Blocked by hold");
  await page.getByRole("button", { name: "Reset example" }).click();
  await expect(cards.last()).toContainText("₹2,500");
});

test("a delayed later snapshot cannot replace a rewound case", async ({ page }) => {
  await page.goto("/explorer");
  await expect(page.locator(".ledger-row")).toHaveCount(6);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let reached!: () => void;
  const pending = new Promise<void>((resolve) => {
    reached = resolve;
  });
  await page.route("**/cases/*?*", async (route) => {
    const cutoff = new URL(route.request().url()).searchParams.get("as_of");
    if (cutoff?.includes("09:10:00")) {
      const response = await route.fetch();
      reached();
      await gate;
      await route.fulfill({ response });
    } else await route.continue();
  });
  await page.getByRole("button", { name: "Step forward" }).click();
  await page.getByRole("button", { name: "Step forward" }).click();
  await pending;
  await page.getByRole("button", { name: "Step back" }).click();
  await page.getByRole("button", { name: "Step back" }).click();
  await expect(page.locator(".ledger-row")).toHaveCount(6);
  release();
  await expect(page.getByText(/Ordered loop/)).toHaveCount(0);
  await expect(page.locator(".ledger-row")).toHaveCount(6);
});

test("print view contains only the server report for this cutoff", async ({ page }) => {
  await page.addInitScript(() => {
    window.print = () => {
      document.body.dataset.report = document.querySelector(".ff-report")?.textContent || "";
    };
  });
  await page.goto("/explorer");
  await page.getByRole("button", { name: "Print / PDF" }).click();
  await expect(page.locator("body")).toHaveAttribute("data-report", /T06/);
  await expect(page.locator("body")).not.toHaveAttribute("data-report", /T07/);
  await expect(page.locator("body")).toHaveAttribute("data-report", /09:08:00Z/);
});
