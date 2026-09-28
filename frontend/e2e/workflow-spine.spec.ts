import { expect, test } from "@playwright/test";

/**
 * Covers the self-contained start of the business workflow spine described in
 * FRONTEND_ARCHITECTURE.md: register -> login -> create org -> create project.
 *
 * Stops before datasource connect -> introspect -> catalog: those steps need a
 * real reachable database for the backend to connect to and introspect, which
 * is an environment/fixture concern (see docs/frontend/README.md's testing section)
 * rather than something this spec can set up on its own. Extend this file once
 * a disposable test datasource is available in the e2e environment.
 */

function unique(label: string) {
  // Date.now() alone collides across parallel workers started in the same
  // millisecond (same org slug -> the second creation fails).
  return `${label}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

test("register, sign in, create an organization, create a project", async ({ page }) => {
  const username = unique("e2e-user");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");

  await page.goto("/register");
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Email").fill(`${username}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();

  await expect(page).toHaveURL(/\/login$/);

  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(page).toHaveURL(/\/orgs$/);

  await page.getByRole("button", { name: "New organization" }).click();
  await page.getByLabel("Name").fill(orgName);
  await page.getByRole("button", { name: "Create organization" }).click();

  await expect(page.getByText(orgName)).toBeVisible();
  await page.getByText(orgName).click();

  await expect(page).toHaveURL(/\/orgs\/[^/]+\/projects$/);
  await page.getByRole("button", { name: "New project" }).click();

  await page.getByLabel("Name", { exact: true }).fill(projectName);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Create project" }).click();

  await expect(page).toHaveURL(/\/orgs\/[^/]+\/projects\/\d+$/);
  await expect(page.getByText(projectName)).toBeVisible();
});
