import { expect, test } from "@playwright/test";

test("a grower opens North block and reads today's recommendation", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Farms" })).toBeVisible();

  await page.getByRole("link", { name: /North block/ }).click();

  await expect(page).toHaveURL(/\/plots\/[^/]+$/);
  await expect(page.getByRole("heading", { level: 1, name: /North block/ })).toBeVisible();
  const today = page.getByRole("region", { name: "Today's recommendation" });
  await expect(today).toBeVisible();
  // "Water for 45 minutes", "Water for 1 h 20 min", or "No irrigation today" - never an error panel.
  await expect(today.getByText(/^(Water for \d+( minutes?| h( \d{2} min)?)|No irrigation today)$/)).toBeVisible();
});
