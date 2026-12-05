import { expect, test } from "@playwright/test";

test("follows the system theme and preserves overrides through sign-in and navigation", async ({ page }) => {
  const lightCanvas = "rgb(245, 246, 247)";
  const darkCanvas = "rgb(17, 25, 35)";
  const theme = page.getByRole("combobox", { name: "Theme", exact: true });
  const body = page.locator("body");

  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/login");
  await expect(theme).toHaveValue("system");
  await expect(body).toHaveCSS("background-color", darkCanvas);
  await expect(page.getByLabel("Username")).toHaveCSS("background-color", "rgb(26, 37, 50)");

  await theme.selectOption("light");
  await expect(body).toHaveCSS("background-color", lightCanvas);
  const response = await page.request.get("/login");
  expect(await response.text()).toContain('<html lang="en" data-theme="light">');
  await page.reload();
  await expect(theme).toHaveValue("light");
  await expect(body).toHaveCSS("background-color", lightCanvas);

  await page.getByLabel("Username").fill("e2e-admin");
  await page.getByLabel("Password").fill(process.env.E2E_PASSWORD ?? "e2e secure password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Hardware catalog" })).toBeVisible();
  await expect(theme).toHaveValue("light");

  await page.emulateMedia({ colorScheme: "light" });
  await theme.selectOption("dark");
  await page.getByRole("link", { name: "Parts lists" }).click();
  await expect(theme).toHaveValue("dark");
  await expect(body).toHaveCSS("background-color", darkCanvas);

  await theme.selectOption("system");
  await expect(body).toHaveCSS("background-color", lightCanvas);
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(body).toHaveCSS("background-color", darkCanvas);
  await page.reload();
  await expect(theme).toHaveValue("system");
});
