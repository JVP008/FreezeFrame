import { test, expect } from "@playwright/test";

test("communities and multi-hop trace track timeline, disclaimer, selection, and rewind cleanly", async ({
  page,
}) => {
  // Register before navigation so initial 09:08 /communities request is never missed.
  const communitiesResponsePromise = page.waitForResponse(
    (res) =>
      res.url().includes("/communities") &&
      decodeURIComponent(res.url()).includes("09:08") &&
      res.request().method() === "GET",
  );

  await page.goto("/explorer");

  // 09:08 default cutoff: relay visible, CommunityPanel & MultiHopEvidence rendered from live HTTP 200.
  const ledger = page.getByRole("region", { name: "Visible transfers" });
  await expect(ledger.getByRole("button")).toHaveCount(6);
  const communitiesRes = await communitiesResponsePromise;
  expect(communitiesRes.status()).toBe(200);
  const communitiesBody = await communitiesRes.json();
  expect(Array.isArray(communitiesBody.members)).toBe(true);
  expect(communitiesBody.disclaimer).toMatch(/not a fraud probability/i);
  expect(communitiesBody.trace).toBeTruthy();

  // Expand Advanced details to inspect CommunityPanel & MultiHopEvidence.
  await page.getByText(/Advanced details · Ranking & graph breakdown/i).click();

  const communityPanel = page.getByRole("region", { name: "Account communities" });
  await expect(communityPanel).toBeVisible();
  await expect(communityPanel.getByText(/Being close in the graph does not prove fraud/i)).toBeVisible();

  const tracePanel = page.getByRole("region", { name: /Multi-hop trace from/i });
  await expect(tracePanel).toBeVisible();
  await expect(tracePanel.getByText("T07")).toHaveCount(0);

  // Clicking a hop selects that transfer in the ledger output.
  const hopT06 = tracePanel.getByRole("button", { name: /T06/ }).first();
  await expect(hopT06).toBeVisible();
  await hopT06.click();
  await expect(page.locator("output")).toContainText("T06");

  // Advance to 09:10: T07 return edge and later-only evidence appear in both ledger and trace.
  const forward = page.getByRole("button", { name: "Step forward" });
  await forward.click();
  await forward.click();
  await expect(ledger.getByRole("button", { name: /T07/ })).toBeVisible();
  await expect(tracePanel.getByText(/T07/).first()).toBeVisible();
  await expect(tracePanel.getByText(/Later/i).first()).toBeVisible();

  // Rewind back to 09:08: T07 and later-only evidence disappear immediately.
  const back = page.getByRole("button", { name: "Step back" });
  await back.click();
  await back.click();
  await expect(ledger.getByRole("button")).toHaveCount(6);
  await expect(tracePanel.getByText("T07")).toHaveCount(0);
  await expect(communityPanel.getByText(/Being close in the graph does not prove fraud/i)).toBeVisible();

  // Rewind to 09:04 / start: no case exists, so CommunityPanel & MultiHopEvidence clear cleanly.
  await page.getByRole("slider", { name: "Evidence timeline" }).press("Home");
  await expect(page.getByText("Nothing flagged at this time")).toBeVisible();
  await expect(communityPanel).toHaveCount(0);
  await expect(tracePanel).toHaveCount(0);
});
