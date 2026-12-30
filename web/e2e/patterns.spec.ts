import { test, expect } from "@playwright/test";
import {
  extractMerchantContextNotes,
  matchPatternsFromEvidence,
  patternDetailHref,
} from "../lib/pattern-match";

const EXPECTED_PATTERNS = [
  "Fan-in",
  "Fan-out",
  "Pass-through",
  "Layering",
  "Circular transactions",
  "Mule chain",
];

test("renders all six known pattern cards, Cytoscape diagrams, and unclassified disclaimer", async ({
  page,
}) => {
  await page.goto("/patterns");

  await expect(page.getByRole("heading", { level: 1, name: "Network Pattern Library" })).toBeVisible();
  await expect(page.getByText(/Illustrative patterns only/i)).toBeVisible();

  const knownSection = page.getByRole("region", { name: "Known network patterns" });
  for (const name of EXPECTED_PATTERNS) {
    await expect(knownSection.getByRole("heading", { level: 2, name })).toBeVisible();
  }

  await expect(knownSection.locator("canvas").first()).toBeVisible();
  await expect(knownSection.locator("article.ffp-card")).toHaveCount(6);

  const unclassified = page.getByRole("region", { name: /Unclassified & Unknown Patterns/i });
  await expect(unclassified).toBeVisible();
  await expect(unclassified.getByText(/does not perform automated/i)).toBeVisible();
});

test("supports search, category filters, no-results state, and clear filters", async ({ page }) => {
  await page.goto("/patterns");

  const search = page.getByRole("searchbox", { name: "Search network patterns" });
  await search.fill("round-tripping");
  await expect(page.locator("article.ffp-card")).toHaveCount(1);
  await expect(page.getByRole("heading", { level: 2, name: "Circular transactions" })).toBeVisible();

  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.locator("article.ffp-card")).toHaveCount(6);

  await page
    .getByRole("group", { name: "Filter by category" })
    .getByRole("button", { name: "Aggregation & Distribution" })
    .click();
  await expect(page.locator("article.ffp-card")).toHaveCount(2);
  await expect(page.getByRole("heading", { level: 2, name: "Fan-in" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Fan-out" })).toBeVisible();

  await search.fill("zzznomatchpattern");
  await expect(page.getByText("No matching patterns")).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).first().click();
  await expect(page.locator("article.ffp-card")).toHaveCount(6);
});

test("opens pattern detail view with interactive graph and returns to library", async ({ page }) => {
  await page.goto("/patterns");

  const card = page.locator("article.ffp-card").filter({ hasText: "Circular transactions" });
  await card.getByRole("button", { name: "Explore details" }).click();

  await expect(page.getByRole("heading", { level: 1, name: "Circular transactions" })).toBeVisible();
  await expect(page.locator(".ffp-detail-canvas canvas").first()).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "How the pattern works" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Important indicators" })).toBeVisible();
  await expect(
    page.getByRole("heading", { level: 2, name: /Legitimate explanations/i }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { level: 2, name: "Investigation considerations" }),
  ).toBeVisible();

  const flowList = page.getByRole("list", { name: "Ordered illustrative transfers" });
  await flowList.getByRole("button", { name: /CY-01/ }).click();
  await expect(page.locator(".ffp-edge-output")).toContainText("CY-01");
  await expect(page.locator(".ffp-edge-output")).toContainText("₹9,000");

  await page.getByRole("button", { name: "Back to Network Pattern Library" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Network Pattern Library" })).toBeVisible();
  await expect(page).toHaveURL(/\/patterns$/);
  await expect(page.locator("article.ffp-card")).toHaveCount(6);
});

test("supports URL deep-linking to pattern detail and handles unknown IDs safely", async ({
  page,
}) => {
  await page.goto(patternDetailHref("circular-transactions"));
  await expect(page.getByRole("heading", { level: 1, name: "Circular transactions" })).toBeVisible();
  await expect(page.locator(".ffp-detail-canvas canvas").first()).toBeVisible();

  await page.getByRole("button", { name: "Back to Network Pattern Library" }).click();
  await expect(page).toHaveURL(/\/patterns$/);
  await expect(page.getByRole("heading", { level: 1, name: "Network Pattern Library" })).toBeVisible();

  await page.goto("/patterns?pattern=nonexistent-pattern");
  await expect(page.getByRole("heading", { level: 1, name: "Network Pattern Library" })).toBeVisible();
  await expect(page.locator("article.ffp-card")).toHaveCount(6);
});

test("pattern matcher maps supported rules, initial vs later evidence, rewind, and unclassified states", () => {
  // Rewind at 09:08 UTC: relay only (no loop yet).
  const at0908 = matchPatternsFromEvidence({
    case_id: "relay-abc123",
    first_reasons: [
      "A forwarded 90% of recent credits via T05 (900000 paise).",
      "B forwarded 66% of recent credits via T06 (600000 paise).",
    ],
    later_reasons: [],
    communitiesUnavailable: true,
  });
  expect(at0908.status).toBe("matched");
  expect(at0908.communityContextChecked).toBe(false);
  expect(at0908.matches.map((m) => m.patternId)).toEqual(["pass-through", "mule-chain"]);
  expect(at0908.matches.every((m) => m.timing === "initial")).toBe(true);

  // Advance to 09:10 UTC: loop arrives in later_reasons without mutating initial matches.
  const at0910 = matchPatternsFromEvidence({
    case_id: "relay-abc123",
    first_reasons: [
      "A forwarded 90% of recent credits via T05 (900000 paise).",
      "B forwarded 66% of recent credits via T06 (600000 paise).",
    ],
    later_reasons: ["Ordered loop closed by T07 from C to A."],
    merchantContextNotes: extractMerchantContextNotes([
      { role: "anchor", merchant_context_note: null },
      { role: "merchant_context", merchant_context_note: "4+ distinct senders settled once." },
    ]),
  });
  expect(at0910.communityContextChecked).toBe(true);
  expect(at0910.matches.map((m) => `${m.patternId}:${m.timing}`)).toEqual([
    "pass-through:initial",
    "mule-chain:initial",
    "circular-transactions:later",
    "fan-in:context",
  ]);

  // Multi-stage relay (3+ hops) surfaces Layering.
  const multiStage = matchPatternsFromEvidence({
    case_id: "relay-multi123",
    first_reasons: ["A forwarded 90% of recent credits via T01."],
    later_reasons: ["Multi-stage relay (3 hops): A -> B -> C -> D (T01, T02, T03)."],
  });
  expect(multiStage.matches.find((m) => m.patternId === "layering")?.timing).toBe("later");

  // Standalone cycle and split IDs.
  const standaloneCycle = matchPatternsFromEvidence({
    case_id: "cycle-def456",
    first_reasons: ["Ordered loop (3 hops): A -> B -> C -> A (T01, T02, T03)."],
  });
  expect(standaloneCycle.matches.map((m) => m.patternId)).toEqual(["circular-transactions"]);

  const standaloneSplit = matchPatternsFromEvidence({
    case_id: "split-ghi789",
    first_reasons: ["Account A split incoming transfer across 3 recipients."],
  });
  expect(standaloneSplit.matches.map((m) => m.patternId)).toEqual(["fan-out"]);

  // Unclassified fallback when evidence does not match any supported pattern.
  const unknown = matchPatternsFromEvidence({
    case_id: "custom-001",
    first_reasons: ["Unusual timing anomaly observed."],
    later_reasons: [],
    merchantContextNotes: extractMerchantContextNotes(null),
    communitiesUnavailable: true,
  });
  expect(unknown.status).toBe("unclassified");
  expect(unknown.matches).toEqual([]);
  expect(unknown.communityContextChecked).toBe(false);
});

test("toggles dark theme and adapts cleanly on narrow mobile viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/patterns");

  await expect(page.getByRole("heading", { level: 1, name: "Network Pattern Library" })).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1,
  );
  expect(overflow).toBe(false);

  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.getByRole("button", { name: /Switch to dark mode/i }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: /Switch to light mode/i }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});

test("live /explorer shows pattern badges, respects UTC rewind, opens new-tab deep link, and supports dark/mobile views", async ({
  page,
  context,
}) => {
  await page.goto("/explorer");

  const badges = page.getByRole("region", { name: "Potential network patterns" });
  await expect(badges).toBeVisible();
  await expect(badges.getByRole("link", { name: /^Pass-through$/i })).toBeVisible();
  await expect(badges.getByRole("link", { name: /^Mule chain$/i })).toBeVisible();
  await expect(badges.getByRole("link", { name: /^Circular transactions$/i })).toHaveCount(0);

  // Advance from 09:08 UTC to 09:10 UTC so T07 closes the loop.
  const forward = page.getByRole("button", { name: "Step forward" });
  const back = page.getByRole("button", { name: "Step back" });
  await forward.click();
  await forward.click();
  await expect(badges.getByRole("link", { name: /^Circular transactions$/i })).toBeVisible();
  await expect(badges.getByText("Later evidence")).toBeVisible();

  // Rewind back to 09:08 UTC: Circular transactions must disappear immediately.
  await back.click();
  await back.click();
  await expect(badges.getByRole("link", { name: /^Circular transactions$/i })).toHaveCount(0);

  // Advance again and verify clicking the link opens /patterns?pattern=circular-transactions in a new tab.
  await forward.click();
  await forward.click();
  const popupPromise = context.waitForEvent("page");
  await badges
    .getByRole("link", { name: /Learn about Circular transactions pattern/i })
    .click();
  const popup = await popupPromise;
  await popup.waitForLoadState();
  await expect(popup).toHaveURL(/\/patterns\?pattern=circular-transactions$/);
  await expect(
    popup.getByRole("heading", { level: 1, name: "Circular transactions" }),
  ).toBeVisible();
  await expect(popup.locator(".ffp-detail-canvas canvas").first()).toBeVisible();
  await popup.close();

  // Dark theme toggle & mobile viewport overflow check on /explorer with PatternBadges mounted.
  await page.getByRole("button", { name: "Toggle theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(badges).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1,
  );
  expect(overflow).toBe(false);
  await page.getByRole("button", { name: "Toggle theme" }).click();
});
