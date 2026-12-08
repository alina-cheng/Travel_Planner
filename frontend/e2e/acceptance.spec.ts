// Fixed M7 acceptance test: the real UI (Leaflet map + FullCalendar) against the backend in demo mode.
// playwright.config.ts (written by the builder) starts both servers; see build/specs/M7.md.
import { expect, test } from "@playwright/test";

// A 1x1 transparent PNG served in place of OpenStreetMap tiles: the test stays offline.
const BLANK_PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=", "base64");

test("plan a trip end to end in demo mode", async ({ page }) => {
  await page.route(/^https?:\/\/(?!localhost|127\.0\.0\.1)/, (route) => {
    if (/tile\.openstreetmap\.org/.test(route.request().url())) {
      return route.fulfill({ status: 200, contentType: "image/png", body: BLANK_PNG });
    }
    return route.abort(); // nothing else may leave the machine
  });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /travel planner/i })).toBeVisible();

  // Interview
  await page.getByLabel(/destinations/i).fill("Tokyo");
  await page.getByLabel(/start date/i).fill("2027-03-27");
  await page.getByLabel(/end date/i).fill("2027-04-02");
  await page.getByLabel(/travelers/i).fill("2 adults, kids 11 and 12");
  await page.getByLabel(/budget/i).fill("6000 USD");
  await page.getByLabel(/interests/i).fill("pokemon, food, temples");
  await page.getByLabel(/constraints/i).fill("peanut allergy");
  await page.getByRole("button", { name: /start interview/i }).click();
  await expect(page.getByRole("group").first().or(page.getByText(/interview complete/i))).toBeVisible({ timeout: 20_000 });

  // Research
  await page.getByRole("tab", { name: /research/i }).click();
  await page.getByRole("button", { name: /research all/i }).click();
  const cards = page.getByRole("article");
  await expect(cards.first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/^(confirmed|reported|estimated|unverified)$/).first()).toBeVisible();

  const activities = page.locator('article[data-category="activities"]');
  await expect(activities.first()).toBeVisible();
  await activities.nth(0).getByRole("button", { name: /^save$/i }).click();
  await expect(activities.nth(0).getByRole("button", { name: /^saved$/i })).toBeVisible();
  await activities.nth(1).getByRole("button", { name: /^save$/i }).click();
  await expect(page.getByRole("button", { name: /^saved$/i })).toHaveCount(2);

  const compareBoxes = page.getByRole("checkbox", { name: /compare/i });
  await compareBoxes.nth(0).check();
  await compareBoxes.nth(1).check();
  await page.getByRole("button", { name: /compare selected/i }).click();
  await expect(page.getByRole("table")).toBeVisible();

  // Itinerary: a real map and a real calendar
  await page.getByRole("tab", { name: /itinerary/i }).click();
  await page.getByRole("button", { name: /auto-draft itinerary/i }).click();
  await expect(page.locator(".leaflet-container")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".fc")).toBeVisible();
  await expect(page.locator(".fc-event").first()).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText(/schedule check/i)).toBeVisible();
});
