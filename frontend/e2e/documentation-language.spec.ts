import { expect, test } from "@playwright/test";

/**
 * Documentation Management — the FR/EN language selector
 * (DOCUMENTATION_MANAGEMENT.md).
 *
 * Covers what the selector is actually for: the labels the *product* writes into
 * the rendered document follow the picked language, in the create dialog and via
 * the editor's own switch, with the live preview following along. The user's own
 * content isn't translated — that's asserted in the backend suite
 * (`test_language.py`), which can seed real catalog rows cheaply.
 *
 * This is the first e2e over the Documentation module; the register → org →
 * project preamble mirrors the other spines rather than sharing a helper, since
 * those helpers all end on an Agents Studio canvas.
 */

const unique = (prefix: string) => `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

test("a document's language can be picked at creation and switched in the editor", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  const username = unique("e2e-doc-lang");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const docTitle = unique("Handover");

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
  await page.getByText(orgName).click();
  await expect(page).toHaveURL(/\/orgs\/[^/]+\/projects$/);

  await page.getByRole("button", { name: "New project" }).click();
  await page.getByLabel("Name", { exact: true }).fill(projectName);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/orgs\/[^/]+\/projects\/\d+$/);

  // --- Create a document in English.
  await page.getByRole("link", { name: "Documentation" }).click();
  await expect(page).toHaveURL(/\/documentation$/);
  await page.getByRole("button", { name: "New document" }).click();
  await page.getByPlaceholder("Delivery documentation").fill(docTitle);
  // A template that actually has a table of contents — the default pick is
  // "Blank", which is a cover and nothing else.
  const templateSelect = page.locator('[data-testid="doc-template"]');
  const technicalReference = templateSelect.locator("option", { hasText: "Technical Reference" });
  await templateSelect.selectOption(await technicalReference.getAttribute("value"));
  await page.locator('[data-testid="doc-language"]').selectOption("en");
  await page.getByRole("button", { name: "Create" }).click();

  // The card's title is a heading, not a link — "Open" is the affordance.
  await expect(page.getByRole("heading", { name: docTitle })).toBeVisible();
  await page.getByRole("button", { name: "Open" }).click();
  await expect(page).toHaveURL(/\/documentation\/\d+$/);

  // The preview is an iframe of the rendered document — the section titles the
  // built-in template seeds are now the language's own defaults.
  const preview = page.frameLocator("iframe");
  await expect(preview.getByText("Contents", { exact: true })).toBeVisible();

  // --- Switch to French from the editor: the preview follows.
  const switcher = page.locator('[data-testid="doc-language-switch"]');
  await expect(switcher).toHaveValue("en");
  await switcher.selectOption("fr");
  await expect(preview.getByText("Sommaire", { exact: true })).toBeVisible();
  await expect(preview.getByText("Contents", { exact: true })).toHaveCount(0);

  // The document's own title is user content — it never changes language.
  await expect(page.getByRole("heading", { name: docTitle })).toBeVisible();
});

/**
 * Two regressions guarded here:
 * - clicking a table-of-contents link in the preview replaced the preview with a
 *   nested copy of the whole app (the `srcDoc` iframe had no URL of its own, so
 *   `#section-12` resolved against the parent page);
 * - a document could only be archived, never deleted.
 */
test("a TOC link scrolls inside the preview, and a document can be deleted", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  const username = unique("e2e-doc-fixes");
  const password = "Test-Password-123!";
  const docTitle = unique("Fixes");

  await page.goto("/register");
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Email").fill(`${username}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("button", { name: "New organization" }).click();
  await page.getByLabel("Name").fill(unique("E2E Org"));
  await page.getByRole("button", { name: "Create organization" }).click();
  await page.getByText(/^E2E Org-/).click();
  await page.getByRole("button", { name: "New project" }).click();
  await page.getByLabel("Name", { exact: true }).fill(unique("E2E Project"));
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Create project" }).click();

  await page.getByRole("link", { name: "Documentation" }).click();
  await page.getByRole("button", { name: "New document" }).click();
  await page.getByPlaceholder("Delivery documentation").fill(docTitle);
  const templateSelect = page.locator('[data-testid="doc-template"]');
  const tech = templateSelect.locator("option", { hasText: "Technical Reference" });
  await templateSelect.selectOption(await tech.getAttribute("value"));
  await page.getByRole("button", { name: "Create" }).click();
  await page.getByRole("button", { name: "Open" }).click();
  await expect(page).toHaveURL(/\/documentation\/\d+$/);

  // --- The TOC link stays inside the document.
  const preview = page.frameLocator("iframe");
  const firstTocLink = preview.locator("ul.toc a").first();
  await expect(firstTocLink).toBeVisible();
  await firstTocLink.click();
  // The preview must still be the document — before the fix the iframe had
  // navigated to the editor route and the TOC was gone.
  await expect(preview.locator("ul.toc")).toBeVisible();
  await expect(preview.locator("#app-root")).toHaveCount(0);
  await expect(page).toHaveURL(/\/documentation\/\d+$/);

  // --- Delete, with its confirmation, alongside Archive.
  await page.getByRole("link", { name: "← Documentation" }).click();
  await expect(page).toHaveURL(/\/documentation$/);
  await expect(page.getByRole("button", { name: "Archive" })).toBeVisible();
  await page.locator('[data-testid="doc-delete"]').click();
  await expect(page.getByText("Delete this document?")).toBeVisible();
  await page.locator('[data-testid="doc-delete-confirm"]').click();
  await expect(page.getByRole("heading", { name: docTitle })).toHaveCount(0);
  await expect(page.getByText("No documents yet")).toBeVisible();
});
