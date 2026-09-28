import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

/**
 * Covers Agents Workspace: register ->
 * login -> create org -> create project -> build an "Agent" in Agents
 * Studio (a Prompt-triggered workflow, Type Explore Data Source, promoted to
 * Active) -> create a Data Source -> open Agents Workspace -> confirm the
 * Agent/Data Source dropdowns list them -> start a chat -> send a message
 * with a file attachment -> confirm the stub assistant reply and the
 * attachment both appear -> reload -> confirm it all persisted.
 *
 * The Agent-dropdown-is-empty case this guards against is a real bug this
 * build hit: a freshly dropped Prompt node's "Type" only defaulted to
 * Explore Data Source in the inspector's own display fallback, never
 * actually written into config until the user touched the dropdown — so the
 * backend's config__trigger_type filter matched nothing. Fixed in
 * workflow-canvas.tsx's defaultConfigForNewNode, which now bakes that
 * default into a new Prompt node's config at creation time.
 */

function unique(label: string) {
  // Date.now() alone collides across parallel workers started in the same
  // millisecond (same org slug -> the second creation fails).
  return `${label}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

/** The "New datasource" drawer is a three-step wizard: Source (kind, then
 * engine) → Connection → Name & AI exposure. Nothing here needs the
 * connection to succeed — the datasource is saved untested. */
async function createPostgresDatasource(page: Page, name: string, database: string) {
  await page.getByRole("button", { name: "New datasource" }).click();
  await page.getByRole("radio", { name: /^SQL database/ }).click();
  await page.getByRole("radio", { name: /^PostgreSQL/ }).click();
  await page.getByLabel("Host").fill("localhost");
  await page.getByLabel("Port").fill("5432");
  await page.getByLabel("Database name").fill(database);
  await page.getByLabel("Username").fill("admin");
  await page.getByLabel("Password").fill("secret");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByRole("button", { name: "Save" }).click();
}

async function dragPaletteNodeToCanvas(page: Page, sourceTestId: string, dropX: number, dropY: number) {
  await page.evaluate(
    ({ sourceTestId, dropX, dropY }) => {
      const source = document.querySelector(`[data-testid="${sourceTestId}"]`) as HTMLElement;
      const target = document.elementFromPoint(dropX, dropY) as HTMLElement;
      const dt = new DataTransfer();
      const opts = { bubbles: true, cancelable: true, dataTransfer: dt, clientX: dropX, clientY: dropY };
      source.dispatchEvent(new DragEvent("dragstart", opts));
      target.dispatchEvent(new DragEvent("dragover", opts));
      target.dispatchEvent(new DragEvent("drop", opts));
      source.dispatchEvent(new DragEvent("dragend", opts));
    },
    { sourceTestId, dropX, dropY }
  );
}

test("build an Agent, start a chat with a Data Source, send a message with an attachment, and confirm it survives a reload", async ({
  page,
}) => {
  const username = unique("e2e-agents-workspace");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("Revenue Explorer");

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

  // --- Build the Agent: a Prompt-triggered workflow, promoted to Active.
  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();
  await dragPaletteNodeToCanvas(page, "palette-prompt", 500, 300);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();
  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await expect(page).toHaveURL(/\/agents-studio$/);
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  // The Edit dialog's Status <select> is the only <select> on the page at
  // this point (no other dropdowns in this dialog).
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();
  // StatusPill renders the raw WorkflowStatus value, lowercase. `.first()`
  // disambiguates from EditableStatusPill's own hover-menu options (§
  // agents-studio-explorer.tsx) — always present in the DOM (just visually
  // hidden via opacity/invisible, not display:none, so its dead-zone-free
  // hover fix works), so an unscoped exact-text match hits both the real
  // pill and the dropdown's own "Active" option.
  await expect(page.getByText("active", { exact: true }).first()).toBeVisible();

  // --- Create a Data Source.
  await page.getByRole("link", { name: "Data Sources" }).click();
  await expect(page).toHaveURL(/\/datasources$/);
  await createPostgresDatasource(page, "Sales DB", "sales");
  await expect(page.getByText("Sales DB")).toBeVisible();

  // --- Agents Workspace: both dropdowns list what was just built.
  await page.getByRole("link", { name: "Agents Workspace" }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  const selects = page.locator("select");
  await expect(selects.nth(0).locator("option", { hasText: agentName })).toHaveCount(1);
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: "Sales DB" });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);
  await expect(page.getByText(agentName)).toBeVisible();
  await expect(page.getByText("Sales DB")).toBeVisible();

  // --- Send a message with a file attachment.
  await page.setInputFiles('input[type="file"]', {
    name: "notes.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("hello agent"),
  });
  await page.locator('textarea[placeholder="Message this Agent…"]').fill("What drove the Q1 revenue spike?");
  // A Server Action call, same as saveAndWait elsewhere in this app — the
  // browser only ever sees a POST to the Next.js server itself, never the
  // Django URL the action calls server-side, so this can't filter by path.
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);

  await expect(page.getByText("What drove the Q1 revenue spike?")).toBeVisible();
  await expect(page.getByText("notes.txt")).toBeVisible();
  await expect(page.getByText(/doesn't produce a chat reply/)).toBeVisible();

  // --- Reload — the conversation and attachment must still be there.
  await page.reload();
  await expect(page.getByText(agentName)).toBeVisible();
  await expect(page.getByText("What drove the Q1 revenue spike?")).toBeVisible();
  await expect(page.getByText("notes.txt")).toBeVisible();
  await expect(page.getByText(/doesn't produce a chat reply/)).toBeVisible();

  // --- Back on the list page, the chat shows up under "Recent chats".
  await page.getByRole("link", { name: "Agents Workspace", exact: true }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  await expect(page.getByRole("cell", { name: agentName, exact: true })).toBeVisible();
});

/**
 * Covers Agents Workspace's "See Workflow" execution view:
 * right-clicking a user prompt message opens a "See
 * Workflow" context menu that navigates to a read-only execution view of the
 * Agent's workflow graph, scoped to that specific message — clicking the
 * Prompt trigger node there must show that message's own prompt text, the
 * session's Data Source, and its attachments (not some other message's).
 */
test("right-clicking a user prompt opens a read-only execution view scoped to that message", async ({ page }) => {
  const username = unique("e2e-agents-execution");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("Support Explorer");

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

  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();
  await dragPaletteNodeToCanvas(page, "palette-prompt", 500, 300);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();
  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await expect(page).toHaveURL(/\/agents-studio$/);
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();

  await page.getByRole("link", { name: "Data Sources" }).click();
  await expect(page).toHaveURL(/\/datasources$/);
  await createPostgresDatasource(page, "Execution DB", "execution");
  await expect(page.getByText("Execution DB")).toBeVisible();

  await page.getByRole("link", { name: "Agents Workspace" }).click();
  const selects = page.locator("select");
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: "Execution DB" });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

  await page.setInputFiles('input[type="file"]', {
    name: "ticket.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("id,status\n1,open"),
  });
  await page.locator('textarea[placeholder="Message this Agent…"]').fill("Why are open tickets rising?");
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);
  await expect(page.getByText("Why are open tickets rising?")).toBeVisible();

  // --- Right-click the user message: only "See Workflow" shows up, and only
  // for the user bubble (not the assistant's stub reply).
  await page.locator('[data-testid="chat-message-user"]').click({ button: "right" });
  await expect(page.locator('[data-testid="chat-context-menu"]')).toBeVisible();
  const seeWorkflow = page.locator('[data-testid="context-menu-see-workflow"]');
  await expect(seeWorkflow).toHaveText("See Workflow");
  await seeWorkflow.click();
  await expect(page).toHaveURL(/\/execution\/\d+$/);

  // --- The canvas renders the Agent's single Prompt node, read-only.
  await page.locator('[data-testid="agent-execution-canvas"]').waitFor();
  const promptNode = page.locator('[data-testid="node-prompt"]');
  await expect(promptNode).toBeVisible();
  await expect(page.locator('[data-testid="prompt-execution-data"]')).toHaveCount(0);

  // --- Clicking it surfaces this exact message's prompt/data source/files.
  await promptNode.click();
  const inspector = page.locator('[data-testid="prompt-execution-data"]');
  await expect(inspector).toBeVisible();
  await expect(inspector.getByText("Why are open tickets rising?")).toBeVisible();
  await expect(inspector.getByText("Execution DB")).toBeVisible();
  await expect(inspector.getByText("ticket.csv")).toBeVisible();

  // --- Reload — still there, still scoped to the right message.
  await page.reload();
  await page.locator('[data-testid="node-prompt"]').click();
  await expect(page.locator('[data-testid="prompt-execution-data"]').getByText("Why are open tickets rising?")).toBeVisible();

  // --- Back to chat.
  await page.getByRole("link", { name: "Back to chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);
});

async function connectNodes(page: Page, sourceLocator: ReturnType<Page["locator"]>, targetLocator: ReturnType<Page["locator"]>) {
  const s = (await sourceLocator.boundingBox())!;
  const t = (await targetLocator.boundingBox())!;
  await page.mouse.move(s.x + s.width, s.y + s.height / 2);
  await page.mouse.down();
  await page.mouse.move(t.x, t.y + t.height / 2, { steps: 10 });
  await page.mouse.up();
}

/**
 * Covers the execution view's "Content" field: a
 * Variable, Document, or Catalog Data node directly wired to the Prompt
 * trigger by an edge shows a "Content" field in the execution view, sourced
 * from that same message — a Prompt Input Variable's Content is the
 * message's text, a Document node's Content is its file attachments, and a
 * Catalog Data node's Content is the session's Data Source name. Built as
 * three isolated two-node graphs (Prompt + one attached node each), not one
 * crowded graph — ties out cleanly with no risk of node cards visually
 * overlapping.
 */
test("a Variable or Catalog Data node wired to the Prompt shows a Content field sourced from that message", async ({
  page,
}) => {
  const username = unique("e2e-agents-content");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const dsName = unique("Content DB");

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

  await page.getByRole("link", { name: "Data Sources" }).click();
  await createPostgresDatasource(page, dsName, "content");
  await expect(page.getByText(dsName)).toBeVisible();

  async function buildAgentAndCheckContent(options: {
    agentName: string;
    secondPaletteTestId: string;
    subtype?: "prompt_input";
    label: string;
    expectedPanelTestId: string;
    expectedContentText: string;
    messageText: string;
  }) {
    await page.getByRole("link", { name: "Agents Studio" }).click();
    await page.getByRole("button", { name: "New workflow" }).click();
    await page.getByPlaceholder("e.g. Nightly catalog check").fill(options.agentName);
    await page.getByRole("button", { name: "Create" }).click();
    await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
    await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

    await dragPaletteNodeToCanvas(page, "palette-prompt", 400, 200);
    const promptNode = page.locator('[data-testid="node-prompt"]');
    await expect(promptNode).toBeVisible();

    const secondNodeTestId = options.secondPaletteTestId.replace("palette-", "node-");
    await dragPaletteNodeToCanvas(page, options.secondPaletteTestId, 800, 200);
    const secondNode = page.locator(`[data-testid="${secondNodeTestId}"]`);
    await expect(secondNode).toBeVisible();
    await secondNode.click();

    // Only custom_input (Variable) still has a sub-type dropdown — Document
    // Input/Output are their own standalone node types,
    // selected directly from the palette instead.
    if (options.subtype) {
      await page.locator('[data-testid="custom-input-subtype"]').selectOption(options.subtype);
      await expect(page.getByText(new RegExp(`"input_type": "${options.subtype}"`))).toBeVisible();
    }
    await page.locator("aside input").first().fill(options.label);
    await expect(page.getByText(options.label, { exact: true })).toBeVisible();

    await connectNodes(page, promptNode, secondNode);
    await expect(page.locator(".react-flow__edge")).toHaveCount(1);

    const [saveResponse] = await Promise.all([
      page.waitForResponse((res) => res.request().method() === "POST"),
      page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
    ]);
    expect(saveResponse.ok()).toBe(true);

    await page.getByRole("link", { name: "← Agents Studio" }).click();
    await page.getByRole("button", { name: `Edit ${options.agentName}` }).click();
    await page.locator("select").selectOption("active");
    await page.getByRole("button", { name: "Save" }).click();

    await page.getByRole("link", { name: "Agents Workspace" }).click();
    await expect(page).toHaveURL(/\/agents-workspace$/);
    // A React Query cache from an earlier scenario in this same test can be
    // stale by the time we get here — reload to force a fresh Agent list.
    await page.reload();
    const selects = page.locator("select");
    await selects.nth(0).selectOption({ label: options.agentName });
    await selects.nth(1).selectOption({ label: dsName });
    await page.getByRole("button", { name: "Start chat" }).click();
    await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

    await page.setInputFiles('input[type="file"]', {
      name: "report.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("fake pdf content"),
    });
    await page.locator('textarea[placeholder="Message this Agent…"]').fill(options.messageText);
    const [sendResponse] = await Promise.all([
      page.waitForResponse((res) => res.request().method() === "POST"),
      page.getByRole("button", { name: "Send" }).click(),
    ]);
    expect(sendResponse.ok()).toBe(true);
    await expect(page.getByText(options.messageText)).toBeVisible();

    await page.locator('[data-testid="chat-message-user"]').click({ button: "right" });
    await page.locator('[data-testid="context-menu-see-workflow"]').click();
    await expect(page).toHaveURL(/\/execution\/\d+$/);
    await page.locator('[data-testid="agent-execution-canvas"]').waitFor();

    const execCanvas = page.locator('[data-testid="agent-execution-canvas"]');
    await execCanvas.getByText(options.label, { exact: true }).click();
    const panel = page.locator(`[data-testid="${options.expectedPanelTestId}"]`);
    await expect(panel).toBeVisible();
    await expect(panel.getByText(options.expectedContentText)).toBeVisible();
  }

  await buildAgentAndCheckContent({
    agentName: unique("Prompt Input Agent"),
    secondPaletteTestId: "palette-custom_input",
    subtype: "prompt_input",
    label: "Prompt Input Var",
    expectedPanelTestId: "variable-execution-data",
    expectedContentText: "What is the Q3 forecast?",
    messageText: "What is the Q3 forecast?",
  });

  // Document is its own standalone palette node type,
  // not a Variable sub-type — dropped directly from the
  // palette, no subtype selection.
  await buildAgentAndCheckContent({
    agentName: unique("Document Agent"),
    secondPaletteTestId: "palette-document",
    label: "Document Var",
    expectedPanelTestId: "document-execution-data",
    expectedContentText: "report.pdf",
    messageText: "See the attached report",
  });

  await buildAgentAndCheckContent({
    agentName: unique("CatalogData Agent"),
    secondPaletteTestId: "palette-catalog_data",
    label: "My Catalog Data",
    expectedPanelTestId: "catalog-data-execution-data",
    expectedContentText: dsName,
    messageText: "Which table has this?",
  });
});

/**
 * Covers Catalog Data's "Groups of Catalog Data" config and "See all data":
 * the node's config lets you multi-select which
 * of DS/Tables/Columns/Relations Catalog it holds (`config.catalog_data_groups`),
 * and the execution view's "See all data" link opens a new tab with exactly
 * those groups' raw JSON (`/catalog-data?datasource={id}&groups=...`) for the
 * session's Data Source — a bare, unstyled page, not the app shell.
 */
test("Catalog Data's Groups config drives what 'See all data' shows in a new tab", async ({ page }) => {
  const username = unique("e2e-catalog-groups");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("Groups Agent");
  const dsName = unique("Groups DB");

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

  await page.getByRole("link", { name: "Data Sources" }).click();
  await createPostgresDatasource(page, dsName, "groups");
  await expect(page.getByText(dsName)).toBeVisible();

  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  await dragPaletteNodeToCanvas(page, "palette-prompt", 400, 200);
  const promptNode = page.locator('[data-testid="node-prompt"]');
  await expect(promptNode).toBeVisible();

  await dragPaletteNodeToCanvas(page, "palette-catalog_data", 800, 200);
  const catalogNode = page.locator('[data-testid="node-catalog_data"]');
  await expect(catalogNode).toBeVisible();
  await catalogNode.click();

  // --- The four groups render as checkboxes (multi-select, not a dropdown),
  // and selecting some writes an array into config, not a single value.
  const groupIds = ["ds", "tables", "columns", "relations"] as const;
  for (const groupId of groupIds) {
    await expect(page.locator(`[data-testid="catalog-data-group-${groupId}"]`)).toBeVisible();
  }
  await page.locator('[data-testid="catalog-data-group-ds"]').check();
  await expect(page.getByText(/"catalog_data_groups": \[\s*"ds"\s*\]/)).toBeVisible();

  await connectNodes(page, promptNode, catalogNode);
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);

  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();

  await page.getByRole("link", { name: "Agents Workspace" }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  await page.reload();
  const selects = page.locator("select");
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: dsName });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

  await page.locator('textarea[placeholder="Message this Agent…"]').fill("Which tables exist?");
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);
  await expect(page.getByText("Which tables exist?")).toBeVisible();

  await page.locator('[data-testid="chat-message-user"]').click({ button: "right" });
  await page.locator('[data-testid="context-menu-see-workflow"]').click();
  await expect(page).toHaveURL(/\/execution\/\d+$/);
  await page.locator('[data-testid="agent-execution-canvas"]').waitFor();

  await page.locator('[data-testid="node-catalog_data"]').click();
  const panel = page.locator('[data-testid="catalog-data-execution-data"]');
  await expect(panel).toBeVisible();
  await expect(panel.getByText(dsName)).toBeVisible();

  const seeAllDataLink = page.locator('[data-testid="see-all-data-link"]');
  await expect(seeAllDataLink).toHaveText("See all data →");
  await expect(seeAllDataLink).toHaveAttribute("href", /\/catalog-data\?datasource=\d+&groups=ds$/);

  // --- Clicking it opens a new tab with a bare (no sidebar/header) page
  // containing exactly the "ds" group — the Data Source's own fields, with
  // its password never included. Rendered as a real key/value JsonTable,
  // not a raw `<pre>` JSON dump.
  const [newPage] = await Promise.all([page.context().waitForEvent("page"), seeAllDataLink.click()]);
  await newPage.waitForLoadState();
  await expect(newPage.getByRole("heading", { name: "Data Source" })).toBeVisible();
  await expect(newPage.getByText(dsName)).toBeVisible();
  // Only the "ds" group was requested — the other three groups' sections
  // must not render at all.
  await expect(newPage.getByRole("heading", { name: "Tables Catalog" })).toHaveCount(0);
  await expect(newPage.getByRole("heading", { name: "Columns Catalog" })).toHaveCount(0);
  await expect(newPage.getByRole("heading", { name: "Relations Catalog" })).toHaveCount(0);
  await expect(newPage.locator("main")).not.toContainText("secret");
  await expect(newPage.locator('nav, aside, [data-testid="app-sidebar"]')).toHaveCount(0);
});

/**
 * Covers the first real (non-preview) execution anywhere in Agents Studio/
 * Workspace: sending a chat message
 * automatically runs every Get Answer node's Prompt Builder against the LLM
 * (backend `get_answer_runner.py`) — the execution view's Get Answer panel
 * links to a bare "See full prompt and answer" page (same convention as
 * "See all data") showing exactly what was sent and what came back.
 *
 * This dev/test environment has no active LLM provider configured, so the
 * real, expected outcome here is the graceful error path — "No active LLM
 * provider configured for this project" — cached and displayed exactly like
 * a successful answer would be, not a crash. Same expectation this app's
 * other real LLM-call test already asserts (agents-studio-spine.spec.ts's
 * "chat with AI" error test).
 */
test("sending a message runs Get Answer against the LLM, and its panel links to the full prompt + result", async ({
  page,
}) => {
  const username = unique("e2e-get-answer-exec");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("Exec Agent");
  const dsName = unique("Exec DB");

  // Wider than the suite's default viewport — same reasoning as
  // agents-studio-spine.spec.ts's Prompt Builder test: node cards at this
  // canvas's default zoom overlap each other (and get misconnected) in a
  // narrower viewport's usable canvas width.
  await page.setViewportSize({ width: 1600, height: 900 });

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

  await page.getByRole("link", { name: "Data Sources" }).click();
  await createPostgresDatasource(page, dsName, "exec");
  await expect(page.getByText(dsName)).toBeVisible();

  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  await dragPaletteNodeToCanvas(page, "palette-prompt", 400, 150);
  const promptNode = page.locator('[data-testid="node-prompt"]');
  await expect(promptNode).toBeVisible();

  await dragPaletteNodeToCanvas(page, "palette-get_answer", 900, 150);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]');
  await expect(getAnswerNode).toBeVisible();
  await getAnswerNode.click();

  // The default Answer Structure step is already there — give it a real
  // structure, then add a Manual step alongside it.
  await page.locator('[data-testid="answer-structure-textarea"]').fill('{\n  "summary": ""\n}');
  await page.locator('[data-testid="answer-structure-textarea"]').blur();
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await page.locator('[data-testid="prompt-builder-add-manual"]').click();
  await page.locator('[data-testid="prompt-builder-manual-config"] textarea').fill("Summarize what the user asked.");
  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toHaveCount(0);

  await connectNodes(page, promptNode, getAnswerNode);
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);

  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();

  await page.getByRole("link", { name: "Agents Workspace" }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  await page.reload();
  const selects = page.locator("select");
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: dsName });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

  await page.locator('textarea[placeholder="Message this Agent…"]').fill("What's driving churn this month?");
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);
  await expect(page.getByText("What's driving churn this month?")).toBeVisible();

  await page.locator('[data-testid="chat-message-user"]').click({ button: "right" });
  await page.locator('[data-testid="context-menu-see-workflow"]').click();
  await expect(page).toHaveURL(/\/execution\/\d+$/);
  await page.locator('[data-testid="agent-execution-canvas"]').waitFor();

  await page.locator('[data-testid="node-get_answer"]').click();
  const panel = page.locator('[data-testid="get-answer-execution-data"]');
  await expect(panel).toBeVisible();

  const link = page.locator('[data-testid="see-full-prompt-and-answer-link"]');
  await expect(link).toHaveText("See full prompt and answer →");
  await expect(link).toHaveAttribute("href", /\/get-answer-result\?session=\d+&message=\d+&node=\d+$/);

  const [newPage] = await Promise.all([page.context().waitForEvent("page"), link.click()]);
  await newPage.waitForLoadState();

  // Get Answer execution is now dispatched to Celery, not run in-request
  // (a real ForEach fan-out could exceed gunicorn's worker timeout and kill
  // the whole message-send request outright, see AGENT_BUILDER.md). The result page — a
  // plain server-rendered read, not a live-polling one — can therefore
  // genuinely load before the worker has picked the task up; reload it
  // (a fresh server fetch each time, not just re-reading stale markup)
  // until it's no longer the "hasn't run for this message" error.
  await expect(async () => {
    await newPage.reload();
    await newPage.waitForLoadState();
    const text = await newPage.locator("pre").innerText();
    expect(text).not.toContain("hasn't run for this message");
  }).toPass({ timeout: 15000 });

  const resultText = await newPage.locator("pre").innerText();
  expect(resultText).toContain('"summary": ""');
  expect(resultText).toContain("Summarize what the user asked.");
  // No active LLM provider in this environment — the graceful error path.
  // Rendered in a separate <p> (get-answer-result/page.tsx's "Error"
  // JsonPageSection), not the <pre> the Prompt lives in — checking
  // `resultText` (the <pre> only) here was a stale assertion that could
  // never pass; the page itself was always correct.
  await expect(newPage.getByText("No active LLM provider configured")).toBeVisible();
  await expect(newPage.locator('nav, aside, [data-testid="app-sidebar"]')).toHaveCount(0);
});

/**
 * Covers the workflow's real result replacing the chat's fixed placeholder
 * reply: when a workflow's single, unambiguous
 * "final step" — a top-level Get Answer node with no outgoing edges — runs,
 * its real result becomes the assistant's chat reply instead of the old
 * fixed placeholder text. This dev environment has no active LLM provider
 * configured, so the "real result" here is the same graceful
 * "No active LLM provider configured" error path every other real-execution
 * smoke test in this suite already exercises — what this test actually
 * proves is the plumbing: no placeholder text ever shows for this shape, a
 * "thinking" indicator takes its place immediately, and useChatSession's
 * live polling (no page reload) eventually replaces it with the real
 * (here: gracefully-failed) content.
 */
test("the workflow's real final Get Answer result becomes the chat reply once it's ready", async ({ page }) => {
  // The whole journey (register → org → project → datasource → agent → chat)
  // plus a real Celery run (up to 20s below) does not fit the default 30s
  // budget on a loaded machine.
  test.setTimeout(90_000);
  const username = unique("e2e-final-step-reply");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("Final Step Agent");
  const dsName = unique("Final Step DB");

  await page.setViewportSize({ width: 1600, height: 900 });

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

  await page.getByRole("link", { name: "Data Sources" }).click();
  await createPostgresDatasource(page, dsName, "finalstep");
  await expect(page.getByText(dsName)).toBeVisible();

  // --- Build the Agent: Prompt -> Get Answer, no outgoing edges from the
  // Get Answer node — the single unambiguous "final step" shape.
  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  await dragPaletteNodeToCanvas(page, "palette-prompt", 400, 150);
  const promptNode = page.locator('[data-testid="node-prompt"]');
  await expect(promptNode).toBeVisible();

  await dragPaletteNodeToCanvas(page, "palette-get_answer", 900, 150);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]');
  await expect(getAnswerNode).toBeVisible();
  await getAnswerNode.click();
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await page.locator('[data-testid="prompt-builder-add-manual"]').click();
  await page.locator('[data-testid="prompt-builder-manual-config"] textarea').fill("What's the answer?");
  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toHaveCount(0);

  await connectNodes(page, promptNode, getAnswerNode);
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);

  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();

  await page.getByRole("link", { name: "Agents Workspace" }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  await page.reload();
  const selects = page.locator("select");
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: dsName });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

  await page.locator('textarea[placeholder="Message this Agent…"]').fill("Go.");
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);

  // No placeholder text ever shows for this shape — a per-message
  // "thinking" indicator takes its place immediately.
  await expect(page.getByText(/doesn't produce a chat reply/)).toHaveCount(0);
  await expect(page.locator('[data-testid="chat-message-pending"]')).toBeVisible();

  // useChatSession's live polling (no reload) eventually replaces the
  // indicator with the real (here: gracefully-failed, no active LLM
  // provider in this environment) content.
  await expect(page.getByText(/couldn't produce an answer/)).toBeVisible({ timeout: 20000 });
  await expect(page.getByText(/No active LLM provider configured/)).toBeVisible();
  await expect(page.locator('[data-testid="chat-message-pending"]')).toHaveCount(0);

  // Reload — the real content persisted, not just a client-side artifact.
  await page.reload();
  await expect(page.getByText(/couldn't produce an answer/)).toBeVisible();
  await expect(page.locator('[data-testid="chat-message-pending"]')).toHaveCount(0);
});

async function confirmReparentIfShown(page: Page) {
  const confirmButton = page.locator('[data-testid="reparent-confirm"]');
  const appeared = await confirmButton
    // Bounded, not a sleep: generous enough for a loaded machine (parallel
    // workers), where React can paint the dialog well after 1.5s — a missed
    // dialog silently leaves the node un-nested.
    .waitFor({ state: "visible", timeout: 5000 })
    .then(() => true)
    .catch(() => false);
  if (appeared) {
    await confirmButton.click();
    await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toHaveCount(0);
  }
}

// Clicking a second node in the Executor's canvas right after selecting a
// first one has been observed to occasionally not register (React Flow's
// onNodeClick not firing, or firing before the aside's re-render from the
// prior click has settled) — re-clicking is always safe here (idempotent,
// read-only selection), so retries rather than a single fixed wait.
async function clickNodeAndWaitForPanel(page: Page, nodeLocator: ReturnType<Page["locator"]>, panelTestId: string) {
  for (let attempt = 0; attempt < 3; attempt++) {
    await nodeLocator.click({ force: true });
    const appeared = await page
      .locator(`[data-testid="${panelTestId}"]`)
      .waitFor({ state: "visible", timeout: 5000 })
      .then(() => true)
      .catch(() => false);
    if (appeared) return;
  }
  throw new Error(`Panel "${panelTestId}" never appeared after clicking the node.`);
}

/**
 * Covers the Executor's If-node branch highlighting: once an If node's Get Answer child has run for a message,
 * whichever of its condition_true/condition_false edges matches the actual
 * outcome — the child's real answer at its Response Value key, compared
 * against the If's Success Condition — renders its label green
 * (workflow-execution-view.tsx's evaluateIfCondition/metConditionEdgeIds).
 * The operator/branch-selection logic itself is covered by
 * workflow-execution-view.test.ts's unit tests, since this dev environment
 * has no active LLM provider configured and so can never produce a real
 * successful answer to assert a green label against end-to-end. This test
 * instead proves the wiring doesn't break anything when the child's Get
 * Answer call fails gracefully (the same "No active LLM provider configured"
 * path exercised above) — both branch edges must still render normally,
 * uncolored, since a failed call has no answer to evaluate against.
 */
test("an If node's branch edges render normally in the Executor when its Get Answer child hasn't produced an answer", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  const username = unique("e2e-if-executor");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("If Exec Agent");
  const dsName = unique("If Exec DB");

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

  await page.getByRole("link", { name: "Data Sources" }).click();
  await createPostgresDatasource(page, dsName, "exec");
  await expect(page.getByText(dsName)).toBeVisible();

  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  // A workflow only counts as an "Agent" (and appears in Agents Workspace's
  // dropdown) once it's Active *and* has a Prompt trigger node
  // (AgentListView's filter, backend views.py) — placed well clear of both
  // the palette (which extends down the left side) and where the If node
  // and its children go below.
  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-prompt", canvasBox.x + 300, canvasBox.y + 450);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();

  await dragPaletteNodeToCanvas(page, "palette-if_condition", 500, 300);
  const ifNode = page.locator('[data-testid="node-if_condition"]').first();
  await ifNode.waitFor();
  for (let i = 0; i < 5; i++) {
    await page.getByLabel("Zoom out").click();
  }
  await page.waitForTimeout(300);
  let ifBox = (await ifNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", ifBox.x + 15, ifBox.y + 15);
  await confirmReparentIfShown(page);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswerNode.waitFor();

  // Configure the Get Answer child: a real Prompt Builder step (so it
  // actually calls the LLM instead of being skipped for an empty prompt)
  // and a Response Value key for the If's Success Condition to check.
  await getAnswerNode.click({ force: true });
  await page.locator('[data-testid="answer-structure-textarea"]').fill('{\n  "response": ""\n}');
  await page.locator('[data-testid="answer-structure-textarea"]').blur();
  await page.locator('[data-testid="response-value-select"]').selectOption("response");
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await page.locator('[data-testid="prompt-builder-add-manual"]').click();
  await page.locator('[data-testid="prompt-builder-manual-config"] textarea').fill("Is this true or false?");
  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toHaveCount(0);

  await ifNode.click({ force: true });
  await expect(page.locator('[data-testid="success-condition"]')).toBeVisible();
  await page.locator('[data-testid="success-condition-operator"]').selectOption("equals");
  await page.locator('[data-testid="success-condition-value"]').fill("true");

  // Two branch targets, well clear of the (now-grown) If container.
  ifBox = (await ifNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-chunk_input", ifBox.x + ifBox.width + 150, ifBox.y + 20);
  const trueTarget = page.locator('[data-testid="node-chunk_input"]').first();
  await trueTarget.waitFor();
  await dragPaletteNodeToCanvas(page, "palette-chunk_input", ifBox.x + ifBox.width + 150, ifBox.y + 220);
  const falseTarget = page.locator('[data-testid="node-chunk_input"]').nth(1);
  await falseTarget.waitFor();

  // Clicked via React Flow's own edge group element (the one onEdgeClick is
  // actually bound to, `data-testid="rf__edge-{id}"`) rather than the label
  // text — a plain text match also hits the aside inspector's own edge-type
  // <select>, which renders every option (including "Default") in the DOM
  // regardless of which is chosen, and force-clicking the label text alone
  // was observed not to reliably trigger edge selection.
  await connectNodes(page, ifNode, trueTarget);
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);
  await page.locator('[data-testid^="rf__edge-"]').click({ force: true });
  await expect(page.locator("aside select")).toBeVisible();
  await page.locator("aside select").selectOption("condition_true");

  await connectNodes(page, ifNode, falseTarget);
  await expect(page.locator(".react-flow__edge")).toHaveCount(2);
  await page.locator('[data-testid^="rf__edge-"]').filter({ hasText: "Default" }).click({ force: true });
  await expect(page.locator("aside select")).toBeVisible();
  await page.locator("aside select").selectOption("condition_false");

  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();

  await page.getByRole("link", { name: "Agents Workspace" }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  await page.reload();
  const selects = page.locator("select");
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: dsName });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

  await page.locator('textarea[placeholder="Message this Agent…"]').fill("true or false?");
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);

  await page.locator('[data-testid="chat-message-user"]').click({ button: "right" });
  await page.locator('[data-testid="context-menu-see-workflow"]').click();
  await expect(page).toHaveURL(/\/execution\/\d+$/);
  await page.locator('[data-testid="agent-execution-canvas"]').waitFor();

  // Both branch edges render — since the Get Answer child's call failed
  // (no active LLM provider in this environment), neither is evaluable, so
  // neither gets the green highlight: both keep the default label color.
  await expect(page.locator(".react-flow__edge-text")).toHaveCount(2);
  const trueLabel = page.getByText("Condition true", { exact: true });
  const falseLabel = page.getByText("Condition false", { exact: true });
  await expect(trueLabel).toBeVisible();
  await expect(falseLabel).toBeVisible();
  await expect(trueLabel).not.toHaveCSS("fill", "rgb(22, 163, 74)");
  await expect(falseLabel).not.toHaveCSS("fill", "rgb(22, 163, 74)");
});

/**
 * Covers the Executor's ForEach loop iteration + JSON Extraction Content:
 * a ForEach's panel shows its real, resolved
 * items with an iteration selector, and a JSON Extraction node nested
 * inside it shows the selected attribute's real value for whichever
 * iteration is currently selected (workflow-execution-view.tsx's
 * resolveLoopItemsArray/resolveExtractedValue — see
 * workflow-execution-view.test.ts for the full resolution-logic unit
 * coverage, since this dev environment has no active LLM provider
 * configured and so can never produce a real successful answer to iterate
 * over end-to-end). This test instead proves the wiring doesn't break
 * anything when the ForEach's feeding Get Answer node hasn't produced an
 * answer yet — both panels must render a graceful "not resolved yet"
 * message, not crash.
 */
test("a ForEach's panel and a nested JSON Extraction's Content render normally in the Executor when the loop's data hasn't resolved yet", async ({
  page,
}) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  const username = unique("e2e-foreach-executor");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("ForEach Exec Agent");
  const dsName = unique("ForEach Exec DB");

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

  await page.getByRole("link", { name: "Data Sources" }).click();
  await createPostgresDatasource(page, dsName, "exec");
  await expect(page.getByText(dsName)).toBeVisible();

  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  // A workflow only counts as an "Agent" once it's Active *and* has a
  // Prompt trigger node — placed well clear of the ForEach graph below.
  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-prompt", canvasBox.x + 300, canvasBox.y + canvasBox.height - 60);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();

  await dragPaletteNodeToCanvas(page, "palette-for_each", 350, 200);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();

  const forEachBox = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", forEachBox.x + forEachBox.width + 120, forEachBox.y);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswerNode.waitFor();
  await getAnswerNode.click();
  await page
    .locator('[data-testid="answer-structure-textarea"]')
    .fill(JSON.stringify({ queries: [{ q: "" }], response: "" }));
  await page.locator('[data-testid="answer-structure-textarea"]').blur();
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await page.locator('[data-testid="prompt-builder-add-manual"]').click();
  await page.locator('[data-testid="prompt-builder-manual-config"] textarea').fill("List the queries.");
  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toHaveCount(0);

  await connectNodes(page, getAnswerNode, forEachNode);
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);
  await forEachNode.click({ force: true });
  await page.locator('[data-testid="loop-items-select"]').selectOption("queries");

  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-json_extraction", forEachBoxAfter.x + 15, forEachBoxAfter.y + 15);
  await confirmReparentIfShown(page);
  const jsonExtractionNode = page.locator('[data-testid="node-json_extraction"]').first();
  await jsonExtractionNode.waitFor();
  await jsonExtractionNode.click({ force: true });
  await page.locator('[data-testid="extract-attribute-select"]').selectOption("q");

  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();

  await page.getByRole("link", { name: "Agents Workspace" }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  await page.reload();
  const selects = page.locator("select");
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: dsName });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

  await page.locator('textarea[placeholder="Message this Agent…"]').fill("List the queries.");
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);

  await page.locator('[data-testid="chat-message-user"]').click({ button: "right" });
  await page.locator('[data-testid="context-menu-see-workflow"]').click();
  await expect(page).toHaveURL(/\/execution\/\d+$/);
  await page.locator('[data-testid="agent-execution-canvas"]').waitFor();

  await clickNodeAndWaitForPanel(page, page.locator('[data-testid="node-json_extraction"]'), "json-extraction-execution-data");
  await expect(page.getByText(/No resolved data yet/)).toBeVisible();

  await clickNodeAndWaitForPanel(page, page.locator('[data-testid="node-for_each"]'), "for-each-execution-data");
  await expect(page.getByText(/No resolved items yet/)).toBeVisible();
  await expect(page.locator('[data-testid="for-each-iteration-select"]')).toHaveCount(0);
});

/**
 * Covers the Executor's Catalog Data "Filter":
 * once enabled, a Catalog Data node's panel gets a "Filtered results"
 * section showing the real matched catalog records (id-based comparison
 * against its linked JSON Extraction node's current array value). See
 * workflow-execution-view.test.ts for the resolution-logic unit coverage
 * (resolveCatalogFilterComparisonArray/filterCatalogRecordsById/
 * summarizeCatalogRecord), since this dev environment has no active LLM
 * provider configured and so can never produce a real successful answer to
 * filter against end-to-end. This test instead proves the wiring renders a
 * graceful "not resolved yet" message rather than crashing.
 */
test("Catalog Data's Filtered results render normally in the Executor when the comparison data hasn't resolved yet", async ({
  page,
}) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  const username = unique("e2e-catalog-filter-executor");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("Catalog Filter Exec Agent");
  const dsName = unique("Catalog Filter Exec DB");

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

  await page.getByRole("link", { name: "Data Sources" }).click();
  await createPostgresDatasource(page, dsName, "exec");
  await expect(page.getByText(dsName)).toBeVisible();

  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  // A workflow only counts as an "Agent" once it's Active *and* has a
  // Prompt trigger node — placed well clear of the ForEach graph below.
  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-prompt", canvasBox.x + 300, canvasBox.y + canvasBox.height - 60);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();

  await dragPaletteNodeToCanvas(page, "palette-for_each", 350, 200);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();

  const forEachBox = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", forEachBox.x + forEachBox.width + 120, forEachBox.y);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswerNode.waitFor();
  await getAnswerNode.click();
  await page
    .locator('[data-testid="answer-structure-textarea"]')
    .fill(JSON.stringify({ queries: [{ ids: [1] }], response: "" }));
  await page.locator('[data-testid="answer-structure-textarea"]').blur();
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await page.locator('[data-testid="prompt-builder-add-manual"]').click();
  await page.locator('[data-testid="prompt-builder-manual-config"] textarea').fill("List the ids.");
  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toHaveCount(0);

  await connectNodes(page, getAnswerNode, forEachNode);
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);
  await forEachNode.click({ force: true });
  await page.locator('[data-testid="loop-items-select"]').selectOption("queries");

  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-json_extraction", forEachBoxAfter.x + 15, forEachBoxAfter.y + 15);
  await confirmReparentIfShown(page);
  const jsonExtractionNode = page.locator('[data-testid="node-json_extraction"]').first();
  await jsonExtractionNode.waitFor();
  await jsonExtractionNode.click({ force: true });
  await page.locator('[data-testid="extract-attribute-select"]').selectOption("ids");

  const jeBox = (await jsonExtractionNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-catalog_data", jeBox.x + jeBox.width + 300, jeBox.y);
  const catalogDataNode = page.locator('[data-testid="node-catalog_data"]');
  await catalogDataNode.waitFor();
  await catalogDataNode.click();
  await page.locator('[data-testid="catalog-data-group-tables"]').check();
  await connectNodes(page, jsonExtractionNode, catalogDataNode);
  await catalogDataNode.click({ force: true });
  await page.locator('[data-testid="catalog-filter-enabled"]').check();
  await page.locator('[data-testid="catalog-filter-field"]').selectOption("table_id");

  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();

  await page.getByRole("link", { name: "Agents Workspace" }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  await page.reload();
  const selects = page.locator("select");
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: dsName });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

  await page.locator('textarea[placeholder="Message this Agent…"]').fill("List the ids.");
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);

  await page.locator('[data-testid="chat-message-user"]').click({ button: "right" });
  await page.locator('[data-testid="context-menu-see-workflow"]').click();
  await expect(page).toHaveURL(/\/execution\/\d+$/);
  await page.locator('[data-testid="agent-execution-canvas"]').waitFor();

  await clickNodeAndWaitForPanel(page, page.locator('[data-testid="node-catalog_data"]'), "catalog-data-execution-data");
  await expect(page.locator('[data-testid="catalog-filter-results"]')).toBeVisible();
  await expect(page.getByText(/Not resolved yet/)).toBeVisible();

  // "See all data" — Filter is enabled here
  // but unresolved (same "no active LLM provider" constraint as every real
  // execution test in this suite — the comparison data can never actually
  // resolve without a real LLM call), so the link stays the plain
  // unfiltered one, with no filterField/filterOperator/filterIds appended —
  // exactly what it was before this fix, not a broken/empty filtered link.
  await expect(page.locator('[data-testid="see-all-data-link"]')).toHaveAttribute("href", /\/catalog-data\?datasource=\d+&groups=tables$/);
});

/**
 * Covers Execute Query's first real (non-preview) execution:
 * sending a chat message automatically runs every
 * `execute_query` node's Query Content against the session's own Trigger
 * Prompt datasource (backend `get_answer_runner.py`) — the execution view's
 * Execute Query panel shows a "Result" section with a "See all data" link
 * (same convention as Catalog Data's own "See all data") to a bare page
 * showing exactly what was run and what came back.
 *
 * This dev/test environment's datasource has no real, reachable database
 * behind it (fake host/port/credentials, same as every other e2e test that
 * creates one) — the real, expected outcome here is the graceful error path
 * (a real connection failure, cached exactly like a successful result would
 * be), not a crash. Same "no active LLM provider" posture every other real
 * execution test in this suite already exercises for Get Answer.
 */
test("sending a message runs Execute Query, and its panel links to a Result 'See all data' page", async ({ page }) => {
  const username = unique("e2e-execute-query-exec");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("Query Exec Agent");
  const dsName = unique("Query Exec DB");

  await page.setViewportSize({ width: 1600, height: 900 });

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

  await page.getByRole("link", { name: "Data Sources" }).click();
  await createPostgresDatasource(page, dsName, "exec");
  await expect(page.getByText(dsName)).toBeVisible();

  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  await dragPaletteNodeToCanvas(page, "palette-prompt", 400, 150);
  const promptNode = page.locator('[data-testid="node-prompt"]');
  await expect(promptNode).toBeVisible();

  await dragPaletteNodeToCanvas(page, "palette-execute_query", 900, 150);
  const executeQueryNode = page.locator('[data-testid="node-execute_query"]');
  await expect(executeQueryNode).toBeVisible();
  await executeQueryNode.click();
  await page.locator('[data-testid="query-content-manual-text"]').fill("SELECT 1");
  await page.locator('[data-testid="query-content-manual-text"]').blur();

  // Wire Prompt -> Execute Query: the langgraph execution engine
  // (docs/AGENTS_ENGINE.md) runs a node only when it's actually reachable
  // from the Prompt through real edges — "the graph IS the execution".
  await connectNodes(page, promptNode, executeQueryNode);
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);

  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();

  await page.getByRole("link", { name: "Agents Workspace" }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  await page.reload();
  const selects = page.locator("select");
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: dsName });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

  await page.locator('textarea[placeholder="Message this Agent…"]').fill("Run the query.");
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);

  await page.locator('[data-testid="chat-message-user"]').click({ button: "right" });
  await page.locator('[data-testid="context-menu-see-workflow"]').click();
  await expect(page).toHaveURL(/\/execution\/\d+$/);
  await page.locator('[data-testid="agent-execution-canvas"]').waitFor();

  await page.locator('[data-testid="node-execute_query"]').click();
  const panel = page.locator('[data-testid="execute-query-execution-data"]');
  await expect(panel).toBeVisible();

  const link = page.locator('[data-testid="execute-query-see-all-data-link"]');
  await expect(link).toHaveText("See all data →");
  await expect(link).toHaveAttribute("href", /\/execute-query-result\?session=\d+&message=\d+&node=\d+$/);

  const [newPage] = await Promise.all([page.context().waitForEvent("page"), link.click()]);
  await newPage.waitForLoadState();

  // Execute Query execution is dispatched to Celery alongside Get Answer's
  // own — the result page can genuinely
  // load before the worker has picked the task up; reload until it's no
  // longer the "hasn't run for this message" error.
  await expect(async () => {
    await newPage.reload();
    await newPage.waitForLoadState();
    const text = await newPage.locator("pre").innerText();
    expect(text).not.toContain("hasn't run for this message");
  }).toPass({ timeout: 15000 });

  const resultText = await newPage.locator("pre").innerText();
  // The "Query" section's <pre> holds the raw query string (same convention
  // as get-answer-result's own "Prompt" section), not a JSON envelope —
  // checking for a `"query": "..."` shape here was a stale assertion that
  // could never pass; execute-query-result/page.tsx never rendered one.
  expect(resultText).toContain("SELECT 1");
  // No real reachable database behind this e2e datasource — the graceful
  // connection-error path. The error itself is the underlying driver's own
  // message (environment-dependent, not worth pinning exact wording to);
  // what's actually being proven is that the page fell through to its
  // "Error" JsonPageSection instead of "Result" — checked by that section's
  // own heading, rendered in a separate <p> from the <pre> `resultText`
  // comes from, same fix as the equivalent Get Answer test above.
  await expect(newPage.getByRole("heading", { name: "Error" })).toBeVisible();
  await expect(newPage.locator('nav, aside, [data-testid="app-sidebar"]')).toHaveCount(0);
});

/**
 * Covers the "Incremental" Variable sub-type in the Executor — its Content panel accumulates every real loop
 * iteration's own value into one numbered text. This dev/test environment
 * has no active LLM provider configured (same recurring constraint as every
 * other real-execution smoke test in this suite), so the ForEach's own Loop
 * Items never resolves — the real, expected outcome here is the graceful
 * "not resolved yet" path, not a crash.
 */
test("Incremental Variable's Content renders normally in the Executor when the loop's data hasn't resolved yet", async ({ page }) => {
  const username = unique("e2e-incremental-exec");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const agentName = unique("Incremental Exec Agent");
  const dsName = unique("Incremental Exec DB");

  await page.setViewportSize({ width: 1600, height: 900 });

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

  await page.getByRole("link", { name: "Data Sources" }).click();
  await createPostgresDatasource(page, dsName, "exec");
  await expect(page.getByText(dsName)).toBeVisible();

  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(agentName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  await dragPaletteNodeToCanvas(page, "palette-prompt", 400, 150);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();

  await dragPaletteNodeToCanvas(page, "palette-for_each", 900, 150);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();

  const forEachBox = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", forEachBox.x + 15, forEachBox.y + 15);
  await confirmReparentIfShown(page);
  const nestedGetAnswer = page.locator('[data-testid="node-get_answer"]').first();
  await nestedGetAnswer.waitFor();
  await nestedGetAnswer.click({ force: true });
  await page.locator("aside input").first().fill("Per-Item");

  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-custom_input", forEachBoxAfter.x + 15, forEachBoxAfter.y + 100);
  await confirmReparentIfShown(page);
  const incrementalNode = page.locator('[data-testid="node-custom_input"]').first();
  await incrementalNode.waitFor();
  await incrementalNode.click({ force: true });
  await page.locator("aside input").first().fill("All Answers");
  await page.locator('[data-testid="custom-input-subtype"]').selectOption("incremental");
  await page.locator('[data-testid="increment-value-edit"]').click();
  await page.locator('[data-testid="increment-value-add-step"]').click();
  await page.locator('[data-testid="increment-value-add-related-item"]').click();
  await page.locator('[data-testid="increment-value-node-select"]').selectOption("get_answer:Per-Item");
  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="increment-value-dialog"]')).toHaveCount(0);

  const [saveResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: /^Save$|^Saving…$/ }).click(),
  ]);
  expect(saveResponse.ok()).toBe(true);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await page.getByRole("button", { name: `Edit ${agentName}` }).click();
  await page.locator("select").selectOption("active");
  await page.getByRole("button", { name: "Save" }).click();

  await page.getByRole("link", { name: "Agents Workspace" }).click();
  await expect(page).toHaveURL(/\/agents-workspace$/);
  await page.reload();
  const selects = page.locator("select");
  await selects.nth(0).selectOption({ label: agentName });
  await selects.nth(1).selectOption({ label: dsName });
  await page.getByRole("button", { name: "Start chat" }).click();
  await expect(page).toHaveURL(/\/agents-workspace\/\d+$/);

  await page.locator('textarea[placeholder="Message this Agent…"]').fill("Go.");
  const [sendResponse] = await Promise.all([
    page.waitForResponse((res) => res.request().method() === "POST"),
    page.getByRole("button", { name: "Send" }).click(),
  ]);
  expect(sendResponse.ok()).toBe(true);

  await page.locator('[data-testid="chat-message-user"]').click({ button: "right" });
  await page.locator('[data-testid="context-menu-see-workflow"]').click();
  await expect(page).toHaveURL(/\/execution\/\d+$/);
  await page.locator('[data-testid="agent-execution-canvas"]').waitFor();

  await page.locator('[data-testid="node-custom_input"]').click();
  const panel = page.locator('[data-testid="variable-execution-data"]');
  await expect(panel).toBeVisible();
  await expect(page.getByText(/No resolved iterations yet/)).toBeVisible();
});
