import { expect, test } from "@playwright/test";

/**
 * The permission model, end to end — the one test that exercises the whole
 * chain (browser -> BFF -> Django -> resolver) rather than any single layer of
 * it. Specified in ROLES_AND_PERMISSIONS.md.
 *
 * The scenario is the one a first ESN engagement actually needs: an external
 * contributor is given a role that excludes Datasources, and must not be able
 * to reach the connection secrets — not through the navigation, and not by
 * typing the URL.
 *
 * Two things in this flow are easy to get wrong and are therefore explicit
 * steps rather than fixtures:
 *
 * 1. **The organization must be hardened first.** In a fresh organization the
 *    `member` role still carries the original role-based inherited read (C-2), so a
 *    narrow project role would still see every module. Applying the
 *    recommended roles is what makes the narrow role mean anything — which is
 *    exactly the point D-11 makes, demonstrated here rather than asserted.
 * 2. **The role is a copy, narrowed.** There is no "build a grid from nothing"
 *    path in the product (§D-4), so the test duplicates Architect and unticks
 *    one module, like a real administrator would.
 */

function unique(label: string) {
  // Date.now() alone collides across parallel workers started in the same
  // millisecond (same org slug -> the second creation fails).
  return `${label}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

const PASSWORD = "Test-Password-123!";

async function register(page: import("@playwright/test").Page, username: string) {
  await page.goto("/register");
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Email").fill(`${username}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/login$/);
}

async function signIn(page: import("@playwright/test").Page, username: string) {
  await page.goto("/login");
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/orgs$/);
}

async function signOut(page: import("@playwright/test").Page) {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
}

test("a role without Datasources hides the module and refuses the URL", async ({ page }) => {
  const admin = unique("e2e-perm-admin");
  const contributor = unique("e2e-perm-contrib");
  const orgName = unique("E2E Perm Org");
  const projectName = unique("E2E Perm Project");
  const roleName = unique("No datasources");

  // The contributor must exist before they can be invited: an invitation
  // resolves an existing account by e-mail (inviting an address with no
  // account yet is not supported).
  await register(page, contributor);
  await register(page, admin);
  await signIn(page, admin);

  // --- the admin sets up an organization and a project ---------------------
  await page.getByRole("button", { name: "New organization" }).click();
  await page.getByLabel("Name").fill(orgName);
  await page.getByRole("button", { name: "Create organization" }).click();
  await expect(page.getByText(orgName)).toBeVisible();
  await page.getByText(orgName).click();
  await expect(page).toHaveURL(/\/orgs\/[^/]+\/projects$/);

  const orgSlug = page.url().match(/\/orgs\/([^/]+)\//)![1];

  await page.getByRole("button", { name: "New project" }).click();
  await page.getByLabel("Name", { exact: true }).fill(projectName);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/orgs\/[^/]+\/projects\/\d+$/);
  const projectUrl = page.url();

  // --- the contributor joins the organization ------------------------------
  await page.goto(`/orgs/${orgSlug}/settings`);
  await page.getByRole("button", { name: "Members" }).click();
  await page.getByRole("button", { name: "Invite member" }).click();
  await page.getByLabel("Email").fill(`${contributor}@example.com`);
  await page.getByRole("button", { name: "Invite", exact: true }).click();
  await expect(page.getByText(`${contributor}@example.com`)).toBeVisible();

  // --- harden the organization (step 1 of the note above) ------------------
  await page.getByRole("button", { name: "Roles" }).click();
  await page.getByRole("button", { name: "Review changes" }).click();
  await page.getByRole("button", { name: /^Apply to \d+ assignment/ }).click();
  await expect(page.getByRole("button", { name: "Review changes" })).toBeHidden();

  // --- a project role that excludes Datasources ----------------------------
  await page.goto(`${projectUrl}/settings`);
  await page.getByRole("button", { name: "Roles" }).click();
  // Two roles are named Architect here: the platform template, and the copy
  // this organization got when it applied the recommended grids. The copy is
  // the one in effect, and the list renders templates before custom roles.
  // The accessible name also carries the scope badge ("Architect project"),
  // hence the prefix match rather than an exact one.
  await page.getByRole("button", { name: /^Architect/ }).last().click();
  await page.getByRole("button", { name: "Duplicate" }).click();
  await page.getByLabel("Name").fill(roleName);
  await page.getByLabel("Code").fill(`e2e_no_ds_${Date.now()}`);
  await page.getByRole("button", { name: "Duplicate", exact: true }).nth(1).click();

  // Untick from the strongest verb down: the grid raises implied verbs when
  // ticking, so clearing `view` first would leave `manage` re-implying it.
  for (const verb of ["Manage", "Edit", "Run", "Approve", "View"]) {
    const box = page.getByLabel(`Datasources — ${verb}`);
    if (await box.isChecked()) await box.uncheck();
  }
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("button", { name: "Save" })).toBeDisabled();

  // --- give it to the contributor -----------------------------------------
  await page.getByRole("button", { name: "Members" }).click();
  await page.getByRole("button", { name: "Add member" }).click();
  await page.getByLabel("Email").fill(`${contributor}@example.com`);
  await page.getByLabel("Role").selectOption({ label: roleName });
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByText(`${contributor}@example.com`)).toBeVisible();

  await signOut(page);

  // --- what the contributor actually sees ----------------------------------
  await signIn(page, contributor);
  await page.goto(projectUrl);

  // Absent, not disabled: a greyed entry advertises a feature we refuse and
  // discloses the project's shape for nothing.
  await expect(page.getByRole("link", { name: "Schema Explorer" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Data Sources" })).toHaveCount(0);

  // ...and the URL is not a way around it.
  await page.goto(`${projectUrl}/datasources`);
  await expect(page.getByText(/not found/i).first()).toBeVisible();
});
