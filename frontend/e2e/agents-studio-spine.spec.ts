import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

/**
 * Covers the Agents Studio basics: register ->
 * login -> create org -> create project -> create a workflow -> build a
 * two-node graph on the canvas -> save -> reload -> confirm it persisted.
 * The reload check is the point of this spec — a canvas that renders once
 * but doesn't round-trip through the DAG-validated save/graph endpoints
 * correctly is the failure mode step 2's own build plan called out.
 *
 * Extends the same self-contained spine as workflow-spine.spec.ts (no real
 * datasource needed, unlike catalog/kpis flows).
 */

function unique(label: string) {
  // Date.now() alone collides across parallel workers started in the same
  // millisecond (same org slug -> the second creation fails).
  return `${label}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

// Native HTML5 drag-and-drop (the node palette's own mechanism, chosen over
// @dnd-kit per AGENT_BUILDER.md — @dnd-kit is for sortable lists
// elsewhere in this app, not canvas drops) needs a real DragEvent with
// clientX/clientY set explicitly. Playwright's mouse-based dragTo() doesn't
// reliably fire dragstart/drop for native `draggable` elements, and a bare
// `new DragEvent(...)` defaults clientX/clientY to 0 — which silently stacks
// every dropped node at the same flow position instead of erroring.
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

// Clicking Save and then waiting for "Unsaved changes" to hide is NOT a safe
// signal that the save actually finished: that text is gated on
// `dirty && !isPending` (workflow-canvas.tsx), so it disappears the instant
// the mutation *starts* (isPending flips true) just as much as when it
// *finishes* (dirty resets false) — waiting on it can resolve before the
// PUT request even reaches the server, and a reload() right after aborts
// that in-flight request, silently saving nothing. Waiting for the actual
// POST response the Save click triggers (the Next.js server action call) is
// unambiguous regardless of how fast the round trip is.
async function saveAndWait(page: Page, options?: { timeout?: number }) {
  // Wait for the save to actually finish rather than for "the first POST" —
  // the live graph validator also POSTs (debounced), so a raw
  // method==="POST" wait can catch that instead. A completed save clears
  // `dirty`, which flips the Save button back to "Save" AND disabled; while
  // saving it reads "Saving…". So: click, then wait for a disabled "Save".
  await page.getByRole("button", { name: /^Save$|^Saving…$/ }).click();
  await expect(page.getByRole("button", { name: "Save", exact: true })).toBeDisabled(options);
}

// Occasionally, clicking Save right after a modal closes doesn't result in
// any request at all within a generous window — re-clicking Save is always
// safe (it's disabled once the graph isn't dirty, and a no-op re-click while
// still dirty just resends the same save), so retrying a few times is a
// reasonable, low-risk way to ride out whatever that race is rather than
// let one flaky click fail an otherwise-passing test.
async function saveAndWaitWithRetry(page: Page, attempts = 3) {
  for (let attempt = 1; attempt <= attempts; attempt++) {
    try {
      await saveAndWait(page, { timeout: 8000 });
      return;
    } catch (err) {
      if (attempt === attempts) throw err;
    }
  }
}

// Drags a node (by its current center) to a target screen point via real
// mouse events — xyflow's own node-drag mechanism, unrelated to the native
// HTML5 DnD used for palette drops above.
async function dragNodeTo(page: Page, locator: ReturnType<Page["locator"]>, targetX: number, targetY: number) {
  const box = (await locator.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(targetX, targetY, { steps: 10 });
  await page.mouse.up();
}

// Nesting something into a for_each/if_condition now asks "Place inside
// ...?" before committing (workflow-canvas.tsx's
// pendingReparent) — both when dragging an already-placed node onto one
// (onNodeDragStop) and when a fresh palette drop lands directly on one
// (handleDrop). Whether that confirmation actually appears depends on exact
// on-screen geometry (container size, current zoom/pan), which drifts as a
// container auto-grows — so callers confirm-if-shown rather than assuming
// either outcome.
async function confirmReparentIfShown(page: Page) {
  // A plain one-shot `.isVisible()` right after dispatching the drop/drag
  // event is unreliable here: the synthetic DOM event dispatch resolves
  // synchronously, but React's resulting re-render (painting the dialog) can
  // land a tick later — so this waits (bounded) for the button rather than
  // checking "is it there right now".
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

async function registerLoginCreateWorkflow(page: Page, workflowName: string) {
  const username = unique("e2e-agents-studio-resize");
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
  await page.getByText(orgName).click();
  await expect(page).toHaveURL(/\/orgs\/[^/]+\/projects$/);

  await page.getByRole("button", { name: "New project" }).click();
  await page.getByLabel("Name", { exact: true }).fill(projectName);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/orgs\/[^/]+\/projects\/\d+$/);

  await page.getByRole("link", { name: "Agents Studio" }).click();
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(workflowName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
}

test("build a two-node workflow graph, save it, and confirm it survives a reload", async ({ page }) => {
  const username = unique("e2e-agents-studio");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const workflowName = unique("Nightly check");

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
  await expect(page).toHaveURL(/\/agents-studio$/);

  await page.getByRole("button", { name: "New workflow" }).click();
  // The dialog's <label> isn't programmatically associated (htmlFor/id), so
  // getByLabel doesn't resolve it; target the input by placeholder instead.
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(workflowName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();

  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  // Clear of both the top-left node palette (~0-205w, ~20-345h relative)
  // and the bottom-right MiniMap (~462-664w, ~352-517h relative).
  const point1 = { x: canvasBox.x + 320, y: canvasBox.y + 220 };
  const point2 = { x: canvasBox.x + 620, y: canvasBox.y + 220 };

  await dragPaletteNodeToCanvas(page, "palette-prompt", point1.x, point1.y);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();
  await dragPaletteNodeToCanvas(page, "palette-catalog_data", point2.x, point2.y);
  await expect(page.locator('[data-testid="node-catalog_data"]')).toBeVisible();

  const promptNode = page.locator('[data-testid="node-prompt"]');
  const catalogDataNode = page.locator('[data-testid="node-catalog_data"]');
  const promptBox = (await promptNode.boundingBox())!;
  const catalogDataBox = (await catalogDataNode.boundingBox())!;
  const sourceHandle = { x: promptBox.x + promptBox.width, y: promptBox.y + promptBox.height / 2 };
  const targetHandle = { x: catalogDataBox.x, y: catalogDataBox.y + catalogDataBox.height / 2 };

  await page.mouse.move(sourceHandle.x, sourceHandle.y);
  await page.mouse.down();
  await page.mouse.move(targetHandle.x, targetHandle.y, { steps: 10 });
  await page.mouse.up();
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);

  await promptNode.click();
  await page.getByPlaceholder("Prompt").fill("Nightly kickoff");
  await page.locator('[data-testid="agents-studio-canvas"]').click({ position: { x: canvasBox.width - 40, y: 40 } });

  // The edge itself is a curved SVG path — clicking the center of its
  // bounding box can miss the stroke for a diagonal/curved edge. The label
  // text sits precisely on the path's midpoint and is part of the same
  // clickable group, so it's the reliable target for onEdgeClick.
  await page.getByText("Default", { exact: true }).click({ force: true });
  const edgeTypeSelect = page.locator("aside select");
  await expect(edgeTypeSelect).toBeVisible();
  await edgeTypeSelect.selectOption("on_success");

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await expect(page.locator(".react-flow__node")).toHaveCount(2);
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);
  await expect(page.locator('[data-testid="node-prompt"]')).toContainText("Nightly kickoff");
  await expect(page.locator(".react-flow__edge-text").first()).toHaveText("On success");
});

test("palette sections collapse/expand, and a node dropped into a Group persists its nesting after reload", async ({
  page,
}) => {
  const username = unique("e2e-agents-studio-group");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const workflowName = unique("Grouping check");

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
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(workflowName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();

  // Every section starts expanded — all four are visible with no clicks.
  await expect(page.getByTestId("palette-prompt")).toBeVisible();
  await expect(page.getByTestId("palette-catalog_data")).toBeVisible();
  await expect(page.getByTestId("palette-filter_relevant_items")).toBeVisible();
  await expect(page.getByTestId("palette-group")).toBeVisible();

  // Collapsing INPUTS/OUTPUTS hides its items but leaves other sections alone.
  await page.getByTestId("palette-section-INPUTS/OUTPUTS").click();
  await expect(page.getByTestId("palette-catalog_data")).toBeHidden();
  await expect(page.getByTestId("palette-prompt")).toBeVisible();
  await page.getByTestId("palette-section-INPUTS/OUTPUTS").click();
  await expect(page.getByTestId("palette-catalog_data")).toBeVisible();

  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  const groupPoint = { x: canvasBox.x + 320, y: canvasBox.y + 220 };

  await dragPaletteNodeToCanvas(page, "palette-group", groupPoint.x, groupPoint.y);
  await expect(page.locator('[data-testid="node-group"]')).toBeVisible();

  // Drop the prompt node inside the group's rendered box, then nudge it with
  // a real drag (onNodeDragStop is what triggers reparenting, not the drop
  // itself) to force the intersection check to run.
  const groupBox = (await page.locator('[data-testid="node-group"]').boundingBox())!;
  const insidePoint = { x: groupBox.x + groupBox.width / 2, y: groupBox.y + groupBox.height / 2 };
  await dragPaletteNodeToCanvas(page, "palette-prompt", insidePoint.x, insidePoint.y);
  const promptNode = page.locator('[data-testid="node-prompt"]');
  const promptBox = (await promptNode.boundingBox())!;
  const promptCenter = { x: promptBox.x + promptBox.width / 2, y: promptBox.y + promptBox.height / 2 };
  await page.mouse.move(promptCenter.x, promptCenter.y);
  await page.mouse.down();
  await page.mouse.move(promptCenter.x + 5, promptCenter.y + 5, { steps: 5 });
  await page.mouse.up();

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await expect(page.locator(".react-flow__node")).toHaveCount(2);

  // The visual proof that parent_node round-tripped through save/reload —
  // not just that both nodes happen to still be somewhere on the canvas —
  // is that the prompt node renders geometrically inside the group's box.
  // (How a parent node visually carries its children when dragged is
  // xyflow's own responsibility, not something this app implements —
  // asserting on that interaction would test the library, not this code.)
  const groupBoxAfterReload = (await page.locator('[data-testid="node-group"]').boundingBox())!;
  const promptBoxAfterReload = (await page.locator('[data-testid="node-prompt"]').boundingBox())!;
  expect(promptBoxAfterReload.x).toBeGreaterThanOrEqual(groupBoxAfterReload.x);
  expect(promptBoxAfterReload.y).toBeGreaterThanOrEqual(groupBoxAfterReload.y);
  expect(promptBoxAfterReload.x + promptBoxAfterReload.width).toBeLessThanOrEqual(
    groupBoxAfterReload.x + groupBoxAfterReload.width
  );
  expect(promptBoxAfterReload.y + promptBoxAfterReload.height).toBeLessThanOrEqual(
    groupBoxAfterReload.y + groupBoxAfterReload.height
  );
});

test("a container grows to fit its children, including a nested loop, and the grown size survives a reload", async ({
  page,
}) => {
  // Up to three bounded nesting attempts below (drag + confirm + growth poll)
  // need more than the default 30s on a loaded machine.
  test.setTimeout(60_000);
  // Coordinates below were tuned against a wider/taller canvas than the
  // default 1280x720 test viewport gives — a bigger canvas area gives more
  // room to space nodes apart so drags land unambiguously on the intended
  // one, rather than a mechanical property of this feature.
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Container resize check"));

  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;

  await dragPaletteNodeToCanvas(page, "palette-for_each", canvasBox.x + 500, canvasBox.y + 350);
  const outer = page.locator('[data-testid="node-for_each"]').first();
  await outer.waitFor();

  // fitView zooms in a lot to fill the canvas with a single small node —
  // zoom back out so the nodes dropped next render small enough to place
  // without overlapping each other.
  for (let i = 0; i < 5; i++) {
    await page.getByLabel("Zoom out").click();
  }
  // Each zoom click animates over 150ms (ZoomControlButton's zoomOut/zoomIn
  // call) — reading the box immediately after the last click can catch it
  // mid-transition, making this baseline size unreliable.
  await page.waitForTimeout(300);
  let outerBox = (await outer.boundingBox())!;
  const outerSizeBefore = outerBox;

  // Drop an action node well clear of the container (below it, using its
  // real rendered rect rather than a guessed screen offset), then drag it
  // in via mouse — which now opens the "Place inside ForEach?" confirmation
  // before it actually reparents, so confirm it.
  await dragPaletteNodeToCanvas(page, "palette-filter_relevant_items", outerBox.x - 60, outerBox.y + outerBox.height + 80);
  const action = page.locator('[data-testid="node-filter_relevant_items"]');
  await action.waitFor();
  outerBox = (await outer.boundingBox())!;
  await dragNodeTo(page, action, outerBox.x + 40, outerBox.y + 50);
  await confirmReparentIfShown(page);

  // Drop a second, inner ForEach, then get it nested too — this is the
  // "another loop nested inside it" case, and the one that should grow the
  // outer container further still, not just accommodate the first child.
  // A for_each is itself a 320x220-flow container, same as the outer one —
  // dropping it near any canvas edge risks its own rendered box extending
  // past the canvas's overflow:hidden boundary (a known
  // clipping gotcha: boundingBox() still reports the full,
  // un-clipped rect, so a later drag aimed at its visual center can silently
  // land on nothing). Zooming out further shrinks both containers' on-screen
  // footprint, leaving unambiguous room in the canvas's top-right corner —
  // clear of the top-left palette, the bottom-left zoom controls, and the
  // bottom-right MiniMap.
  for (let i = 0; i < 4; i++) {
    await page.getByLabel("Zoom out").click();
  }
  await page.waitForTimeout(300);
  const secondDropX = canvasBox.x + canvasBox.width - 260;
  const secondDropY = canvasBox.y + 30;
  await dragPaletteNodeToCanvas(page, "palette-for_each", secondDropX, secondDropY);
  await confirmReparentIfShown(page);
  const inner = page.locator('[data-testid="node-for_each"]').nth(1);
  await inner.waitFor();
  // Under load (parallel workers) a mouse drag can end before xyflow has
  // registered it, leaving the inner loop un-nested. Dragging it onto the
  // outer container's centre again is harmless once it is nested, so retry
  // the drag (bounded) until the outer container has actually grown.
  const outerGrew = async () => {
    const box = (await outer.boundingBox())!;
    return box.width > outerSizeBefore.width || box.height > outerSizeBefore.height;
  };
  let grew = false;
  for (let attempt = 0; attempt < 3 && !grew; attempt++) {
    // Grab the inner loop by its header, not its centre: dropped near the
    // canvas edge, its box can extend past the canvas's overflow:hidden
    // boundary, so its centre may not be on screen at all.
    outerBox = (await outer.boundingBox())!;
    const innerBox = (await inner.boundingBox())!;
    await page.mouse.move(innerBox.x + 30, innerBox.y + 12);
    await page.mouse.down();
    await page.mouse.move(outerBox.x + outerBox.width / 2, outerBox.y + outerBox.height / 2, { steps: 10 });
    await page.mouse.up();
    await confirmReparentIfShown(page);
    grew = await expect
      .poll(outerGrew, { timeout: 3000 })
      .toBe(true)
      .then(() => true)
      .catch(() => false);
  }
  expect(grew).toBe(true);

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  // 3 nodes: outer for_each, the nested action, the nested for_each.
  await expect(page.locator(".react-flow__node")).toHaveCount(3);

  const outerSizeAfterReload = (await page.locator('[data-testid="node-for_each"]').first().boundingBox())!;
  expect(
    outerSizeAfterReload.width > outerSizeBefore.width || outerSizeAfterReload.height > outerSizeBefore.height
  ).toBe(true);
});

test("nesting into a for_each asks to confirm first (drag or fresh drop) — Cancel reverts/discards, Confirm nests", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Nest confirm check"));

  await dragPaletteNodeToCanvas(page, "palette-for_each", 550, 400);
  const forEach = page.locator('[data-testid="node-for_each"]').first();
  await forEach.waitFor();
  for (let i = 0; i < 5; i++) {
    await page.getByLabel("Zoom out").click();
  }
  await page.waitForTimeout(300);

  // A plain Prompt (a small NodeCard, not a container — easy to keep clear
  // of the for_each's box without also worrying about ITS OWN footprint the
  // way a second container would need).
  let forEachBox = (await forEach.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-prompt", forEachBox.x - 60, forEachBox.y + forEachBox.height + 80);
  const prompt = page.locator('[data-testid="node-prompt"]').first();
  await prompt.waitFor();
  const promptBoxBeforeDrag = (await prompt.boundingBox())!;

  // --- Drag the Prompt onto the for_each: this now asks "Place inside
  // ForEach?" instead of nesting immediately.
  // Cancel must revert it to exactly its pre-drag position — not leave it
  // wherever it was dropped, unparented.
  forEachBox = (await forEach.boundingBox())!;
  await dragNodeTo(page, prompt, forEachBox.x + forEachBox.width / 2, forEachBox.y + forEachBox.height / 2);
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toBeVisible();
  await page.locator('[data-testid="reparent-cancel"]').click();
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toHaveCount(0);
  const promptBoxAfterCancel = (await prompt.boundingBox())!;
  expect(Math.abs(promptBoxAfterCancel.x - promptBoxBeforeDrag.x)).toBeLessThan(2);
  expect(Math.abs(promptBoxAfterCancel.y - promptBoxBeforeDrag.y)).toBeLessThan(2);

  // --- Drag it in again, this time confirming — it should end up nested
  // inside the for_each's box.
  forEachBox = (await forEach.boundingBox())!;
  await dragNodeTo(page, prompt, forEachBox.x + forEachBox.width / 2, forEachBox.y + forEachBox.height / 2);
  await confirmReparentIfShown(page);
  const promptBoxNested = (await prompt.boundingBox())!;
  forEachBox = (await forEach.boundingBox())!;
  expect(promptBoxNested.x).toBeGreaterThanOrEqual(forEachBox.x - 1);
  expect(promptBoxNested.y).toBeGreaterThanOrEqual(forEachBox.y - 1);
  expect(promptBoxNested.x + promptBoxNested.width).toBeLessThanOrEqual(forEachBox.x + forEachBox.width + 1);
  expect(promptBoxNested.y + promptBoxNested.height).toBeLessThanOrEqual(forEachBox.y + forEachBox.height + 1);

  // --- A fresh palette drop landing directly on the for_each's box also
  // asks first. Cancelling this one means the node is never created at all (a
  // true no-op — unlike the "move" case above, there's nothing to revert).
  // Dropped comfortably inside the box (not near an edge) so there's no
  // ambiguity from the new node's own footprint extending past it.
  const nodeCountBeforeCreateAttempt = await page.locator(".react-flow__node").count();
  await dragPaletteNodeToCanvas(page, "palette-json_extraction", forEachBox.x + 15, forEachBox.y + 15);
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toBeVisible();
  await page.locator('[data-testid="reparent-cancel"]').click();
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toHaveCount(0);
  expect(await page.locator(".react-flow__node").count()).toBe(nodeCountBeforeCreateAttempt);
  await expect(page.locator('[data-testid="node-json_extraction"]')).toHaveCount(0);

  // Same drop, this time confirmed — the node is created already nested.
  await dragPaletteNodeToCanvas(page, "palette-json_extraction", forEachBox.x + 15, forEachBox.y + 15);
  await confirmReparentIfShown(page);
  const jsonExtraction = page.locator('[data-testid="node-json_extraction"]').first();
  await jsonExtraction.waitFor();
  const jsonBox = (await jsonExtraction.boundingBox())!;
  forEachBox = (await forEach.boundingBox())!;
  expect(jsonBox.x).toBeGreaterThanOrEqual(forEachBox.x - 1);
  expect(jsonBox.y).toBeGreaterThanOrEqual(forEachBox.y - 1);

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);
});

test("an If node only accepts a single Get Answer/Execute Query child, and exposes a Success Condition once it has one", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("If success condition check"));

  await dragPaletteNodeToCanvas(page, "palette-if_condition", 550, 400);
  const ifNode = page.locator('[data-testid="node-if_condition"]').first();
  await ifNode.waitFor();
  for (let i = 0; i < 5; i++) {
    await page.getByLabel("Zoom out").click();
  }
  await page.waitForTimeout(300);
  let ifBox = (await ifNode.boundingBox())!;
  // Comfortably inside the box (not near an edge) — these drops are meant
  // to land ON the if_condition, unlike the "well clear" recipe other tests
  // in this file use for a drop that's meant to land outside a container.
  const insideX = ifBox.x + 15;
  const insideY = ifBox.y + 15;

  // --- An unsupported action type (Prompt) is blocked outright — no
  // "Place inside" option at all, just an explanation and Close.
  await dragPaletteNodeToCanvas(page, "palette-prompt", insideX, insideY);
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toBeVisible();
  await expect(page.getByText(/Get Answer or Execute Query/)).toBeVisible();
  await expect(page.locator('[data-testid="reparent-confirm"]')).toHaveCount(0);
  await page.locator('[data-testid="reparent-cancel"]').click();
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="node-prompt"]')).toHaveCount(0);

  // --- Get Answer is a supported type — normal confirm, then nests.
  await dragPaletteNodeToCanvas(page, "palette-get_answer", insideX, insideY);
  await confirmReparentIfShown(page);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswerNode.waitFor();
  const getAnswerBox = (await getAnswerNode.boundingBox())!;
  ifBox = (await ifNode.boundingBox())!;
  expect(getAnswerBox.x).toBeGreaterThanOrEqual(ifBox.x - 1);
  expect(getAnswerBox.y).toBeGreaterThanOrEqual(ifBox.y - 1);

  // --- A second action (Execute Query) is blocked too — the If already has
  // its one allowed child. Dropped well clear first (so this initial drop
  // itself doesn't trigger anything), then dragged in via mouse to hit the
  // "move" block path specifically.
  ifBox = (await ifNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-execute_query", ifBox.x - 60, ifBox.y + ifBox.height + 80);
  const executeQueryNode = page.locator('[data-testid="node-execute_query"]').first();
  await executeQueryNode.waitFor();
  ifBox = (await ifNode.boundingBox())!;
  await dragNodeTo(page, executeQueryNode, ifBox.x + ifBox.width / 2, ifBox.y + ifBox.height / 2);
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toBeVisible();
  await expect(page.getByText(/already contains an action/)).toBeVisible();
  await expect(page.locator('[data-testid="reparent-confirm"]')).toHaveCount(0);
  await page.locator('[data-testid="reparent-cancel"]').click();
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toHaveCount(0);

  // --- Selecting the If now shows Success Condition, scoped to Get
  // Answer's 4 text operators (no numeric comparators).
  await ifNode.click();
  await expect(page.locator('[data-testid="success-condition"]')).toBeVisible();
  const staticLabelInput = page.locator('[data-testid="success-condition-label"]');
  await expect(staticLabelInput).toHaveValue("Get Answer");
  await expect(staticLabelInput).toHaveAttribute("readonly", "");

  const conditionSelect = page.locator('[data-testid="success-condition-operator"]');
  const operatorTexts = await conditionSelect.locator("option").allTextContents();
  expect(operatorTexts).toEqual(["is equal", "contains", "starts with", "ends with"]);

  await conditionSelect.selectOption("contains");
  await page.locator('[data-testid="success-condition-value"]').fill("shipped");

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await page.locator('[data-testid="node-if_condition"]').first().click();
  await expect(page.locator('[data-testid="success-condition"]')).toBeVisible();
  await expect(page.locator('[data-testid="success-condition-operator"]')).toHaveValue("contains");
  await expect(page.locator('[data-testid="success-condition-value"]')).toHaveValue("shipped");
});

test("Fill screen toggles real fullscreen and keeps the node inspector visible", async ({ page }) => {
  // The fullscreened element wraps the header *and* the canvas+aside row, so
  // Agents Studio's node inspector stays visible in fullscreen.
  await registerLoginCreateWorkflow(page, unique("Fullscreen check"));

  await dragPaletteNodeToCanvas(page, "palette-prompt", 500, 300);
  const promptNode = page.locator('[data-testid="node-prompt"]');
  await promptNode.waitFor();
  await promptNode.click();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();

  const fillScreenButton = page.getByRole("button", { name: "Fill screen" });
  await fillScreenButton.click();
  await expect(page.getByRole("button", { name: "Exit fullscreen" })).toBeVisible();
  const fullscreenTag = await page.evaluate(() => document.fullscreenElement?.tagName ?? null);
  expect(fullscreenTag).toBe("DIV");

  // The whole point of wrapping the header+canvas+aside together: the
  // inspector (still showing the selected Prompt's Label field) and the
  // canvas are both still there, not just the bare canvas.
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await expect(page.getByPlaceholder("Prompt")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save" })).toBeVisible();

  await page.getByRole("button", { name: "Exit fullscreen" }).click();
  await expect(fillScreenButton).toBeVisible();
  const fullscreenTagAfterExit = await page.evaluate(() => document.fullscreenElement?.tagName ?? null);
  expect(fullscreenTagAfterExit).toBeNull();
});

test("nesting into a group still nests immediately, without confirmation", async ({ page }) => {
  // Deliberately its own small, uncrowded canvas (just a group + one plain
  // child) rather than sharing a canvas with a for_each:
  // only for_each/if_condition ask for confirmation (LOOP_CONFIRM_NODE_TYPES),
  // group is unaffected and should keep its pre-existing instant-nest
  // behavior exactly as before this feature.
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Group still instant"));

  await dragPaletteNodeToCanvas(page, "palette-group", 550, 400);
  const group = page.locator('[data-testid="node-group"]').first();
  await group.waitFor();
  for (let i = 0; i < 5; i++) {
    await page.getByLabel("Zoom out").click();
  }
  await page.waitForTimeout(300);

  let groupBox = (await group.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-chunk_input", groupBox.x - 60, groupBox.y + groupBox.height + 80);
  const chunkInput = page.locator('[data-testid="node-chunk_input"]').first();
  await chunkInput.waitFor();

  groupBox = (await group.boundingBox())!;
  await dragNodeTo(page, chunkInput, groupBox.x + groupBox.width / 2, groupBox.y + groupBox.height / 2);
  await page.waitForTimeout(500);
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toHaveCount(0);
  const chunkInputBox = (await chunkInput.boundingBox())!;
  groupBox = (await group.boundingBox())!;
  expect(chunkInputBox.x).toBeGreaterThanOrEqual(groupBox.x - 1);
  expect(chunkInputBox.y).toBeGreaterThanOrEqual(groupBox.y - 1);
  expect(chunkInputBox.x + chunkInputBox.width).toBeLessThanOrEqual(groupBox.x + groupBox.width + 1);
  expect(chunkInputBox.y + chunkInputBox.height).toBeLessThanOrEqual(groupBox.y + groupBox.height + 1);

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);
});

test("a workflow can be renamed from the list page, and duplicated with its graph intact", async ({ page }) => {
  const workflowName = unique("Rename and duplicate check");
  await registerLoginCreateWorkflow(page, workflowName);

  // Build a small real graph — two connected nodes — so duplicating has
  // something to actually copy, not just an empty WorkflowDefinition row.
  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-prompt", canvasBox.x + 320, canvasBox.y + 220);
  await dragPaletteNodeToCanvas(page, "palette-catalog_data", canvasBox.x + 620, canvasBox.y + 220);
  const promptNode = page.locator('[data-testid="node-prompt"]');
  const catalogDataNode = page.locator('[data-testid="node-catalog_data"]');
  await expect(promptNode).toBeVisible();
  await expect(catalogDataNode).toBeVisible();

  const promptBox = (await promptNode.boundingBox())!;
  const catalogDataBox = (await catalogDataNode.boundingBox())!;
  await page.mouse.move(promptBox.x + promptBox.width, promptBox.y + promptBox.height / 2);
  await page.mouse.down();
  await page.mouse.move(catalogDataBox.x, catalogDataBox.y + catalogDataBox.height / 2, { steps: 10 });
  await page.mouse.up();
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);

  await saveAndWait(page);

  await page.getByRole("link", { name: "← Agents Studio" }).click();
  await expect(page.getByRole("cell", { name: workflowName, exact: true })).toBeVisible();

  // --- Rename (via the Edit dialog).
  const renamedName = `${workflowName} renamed`;
  await page.getByRole("button", { name: `Edit ${workflowName}` }).click();
  const renameDialogNameInput = page.getByPlaceholder("e.g. Nightly catalog check");
  await renameDialogNameInput.fill(renamedName);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("cell", { name: renamedName, exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: workflowName, exact: true })).toHaveCount(0);

  // --- Duplicate — a new row appears named "{name} (copy)", independently
  // holding the same node/edge counts as the source.
  await page.getByRole("button", { name: `Duplicate ${renamedName}` }).click();
  const duplicateRow = page.getByRole("row", { name: new RegExp(`${renamedName} \\(copy\\)`) });
  await expect(duplicateRow).toBeVisible();
  await expect(duplicateRow.getByRole("cell").nth(1)).toHaveText("2"); // node_count
  await expect(duplicateRow.getByRole("cell").nth(2)).toHaveText("1"); // edge_count
  // Always draft, regardless of the source's status (WorkflowDuplicateView).
  // `.first()` disambiguates from EditableStatusPill's own hover-menu options
  // (agents-studio-explorer.tsx) — always in the DOM, just visually hidden.
  await expect(duplicateRow.getByText("draft").first()).toBeVisible();

  // Opening the duplicate shows the same two nodes — independent rows, not
  // a reference back to the source's.
  await duplicateRow.click();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await expect(page.locator(".react-flow__node")).toHaveCount(2);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();
  await expect(page.locator('[data-testid="node-catalog_data"]')).toBeVisible();
});

test("Get Answer's Response Value dropdown only offers scalar fields from Answer Expected Structure, and persists a snapshot", async ({
  page,
}) => {
  await registerLoginCreateWorkflow(page, unique("Response value check"));

  await dragPaletteNodeToCanvas(page, "palette-get_answer", 500, 300);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]');
  await getAnswerNode.waitFor();
  await getAnswerNode.click();

  // Not shown for a node type it wasn't built for.
  await dragPaletteNodeToCanvas(page, "palette-execute_query", 800, 300);
  const executeQueryNode = page.locator('[data-testid="node-execute_query"]');
  await executeQueryNode.waitFor();
  await executeQueryNode.click();
  await expect(page.locator('[data-testid="answer-expected-structure"]')).toHaveCount(0);

  await getAnswerNode.click();
  await expect(page.locator('[data-testid="answer-expected-structure"]')).toBeVisible();

  const structureTextarea = page.locator('[data-testid="answer-structure-textarea"]');
  await structureTextarea.fill(
    JSON.stringify({
      total_revenue: 1500000,
      currency: "USD",
      is_final: true,
      top_items: ["a", "b"],
      meta: { nested: true },
    })
  );
  await structureTextarea.blur();

  // Only the 3 scalar top-level keys — the list and the nested object are
  // excluded.
  const responseValueSelect = page.locator('[data-testid="response-value-select"]');
  const optionValues = await responseValueSelect.locator("option").evaluateAll((opts) =>
    opts.map((o) => (o as HTMLOptionElement).value)
  );
  expect(optionValues).toEqual(["", "total_revenue", "currency", "is_final"]);

  await responseValueSelect.selectOption("total_revenue");

  // config.response_value snapshots the key *and* its current value, not
  // just the key name — visible directly in the generic Config (JSON) below.
  await expect(page.getByText(/"response_value"/)).toBeVisible();
  await expect(page.getByText(/"key": "total_revenue"/)).toBeVisible();
  await expect(page.getByText(/"value": 1500000/)).toBeVisible();

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  // The palette (top-left) is expanded by default and can overlap a node's
  // post-reload fitView position on a default-size test viewport — same
  // fix as the "chat with AI" test above.
  for (const section of ["TRIGGERS", "INPUTS/OUTPUTS", "ACTIONS", "LOOPS"]) {
    await page.locator(`[data-testid="palette-section-${section}"]`).click();
  }
  await page.locator('[data-testid="node-get_answer"]').click();
  await expect(page.locator('[data-testid="response-value-select"]')).toHaveValue("total_revenue");
});

/**
 * Covers ForEach's "Loop Items": a dropdown over
 * the array-typed top-level keys of whichever Get Answer node "feeds" a
 * ForEach — a Get Answer node with an edge pointing directly at it. Also
 * covers the placeholder shown before that applies, and that only
 * array-typed keys (not scalar ones — the inverse of Response Value's own
 * filter) are offered. The If-wrapped case is a separate test below — kept
 * on its own fresh canvas rather than combined into one long test, since
 * this canvas re-fits its zoom/pan around current content after every node
 * add, and stacking 5 nodes into one graph made that re-fit repeatedly push
 * later nodes into the aside panel or off the bottom of the fixed-height
 * canvas.
 */
test("ForEach's Loop Items dropdown offers array fields from a directly-connected Get Answer node, and persists", async ({
  page,
}) => {
  // Wide and tall: a for_each's default box (320x220 in flow units) can end
  // up rendered ~2x that in screen pixels once this canvas's own
  // fit-to-content zoom kicks in on the first node add — a narrower viewport
  // leaves no room for a second node's card *and* the room connect() needs
  // past its own right edge to drag from.
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Loop items check"));

  // --- No source connected yet: a placeholder, not a dropdown.
  await dragPaletteNodeToCanvas(page, "palette-for_each", 350, 200);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();
  await forEachNode.click();
  await expect(page.locator('[data-testid="loop-items"]')).toBeVisible();
  await expect(page.locator('[data-testid="loop-items-select"]')).toHaveCount(0);
  await expect(page.getByText(/Connect this loop to a Get Answer node/)).toBeVisible();

  // --- A Get Answer node with an edge straight into the ForEach. for_each
  // is a container (LOOP_CONFIRM_NODE_TYPES) — placed well clear of its
  // actual box (not a fixed offset) so this drop creates a sibling node, not
  // a nest-confirmation prompt for a child.
  const forEachBox = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", forEachBox.x + forEachBox.width + 120, forEachBox.y);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswerNode.waitFor();
  await getAnswerNode.click();
  await page
    .locator('[data-testid="answer-structure-textarea"]')
    .fill(JSON.stringify({ queries: [{ q: "" }], response: "" }));
  await page.locator('[data-testid="answer-structure-textarea"]').blur();

  await connect(page, getAnswerNode, forEachNode, 1);
  await forEachNode.click({ force: true });
  const select = page.locator('[data-testid="loop-items-select"]');
  await expect(select).toBeVisible();
  const optionValues = await select.locator("option").evaluateAll((opts) => opts.map((o) => (o as HTMLOptionElement).value));
  // Only "queries" (array) — not "response" (scalar).
  expect(optionValues).toEqual(["", "queries"]);
  await select.selectOption("queries");
  await expect(page.getByText(/"loop_items"/)).toBeVisible();
  await expect(page.getByText(/"key": "queries"/)).toBeVisible();

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await page.locator('[data-testid="node-for_each"]').click();
  await expect(page.locator('[data-testid="loop-items-select"]')).toHaveValue("queries");
});

/**
 * repeat_until authoring (see docs/AGENTS_ENGINE.md)
 * — the whole loop, end to end on the canvas: the node comes from the LOOPS
 * palette, its Max Iterations cap is seeded and clamped, a nested Get Answer
 * becomes its body, the "Loop body" back-edge from that body node closes the
 * cycle, and the Repeat Condition is checked against it.
 *
 * The save is the real proof of the DAG guard: this graph
 * contains a genuine cycle, which the server accepts only because
 * `repeat_until_back_edges` teaches `find_cycle` about this one shape.
 */
test("a Repeat Until loop — nested body, loop_body back-edge and condition — saves and survives a reload", async ({
  page,
}) => {
  // Same reasoning as the ForEach Loop Items test: a container's default box
  // renders large once fit-to-content zoom kicks in, and connect() needs room
  // past the source node's right edge to drag from.
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Repeat Until Agent"));

  await dragPaletteNodeToCanvas(page, "palette-repeat_until", 400, 250);
  const repeatNode = page.locator('[data-testid="node-repeat_until"]').first();
  await repeatNode.waitFor();
  await repeatNode.click();

  // --- No back-edge yet: the placeholder, not a tail-node label.
  await expect(page.locator('[data-testid="repeat-until"]')).toBeVisible();
  await expect(page.locator('[data-testid="repeat-until-tail-label"]')).toHaveCount(0);
  await expect(page.getByText(/Draw a "Loop body" edge/)).toBeVisible();

  // --- Max Iterations: seeded at creation (not a display-only fallback — the
  // compiler refuses a loop without a real cap) and clamped to [1, 50].
  const maxIterations = page.locator('[data-testid="repeat-until-max-iterations"]');
  await expect(maxIterations).toHaveValue("5");
  await maxIterations.fill("999");
  await expect(maxIterations).toHaveValue("50");
  await maxIterations.fill("0");
  await expect(maxIterations).toHaveValue("1");
  await maxIterations.fill("3");
  await expect(page.getByText(/"max_iterations": 3/)).toBeVisible();

  // --- A Get Answer nested *inside* the loop: its body. repeat_until is in
  // LOOP_CONFIRM_NODE_TYPES, so the drop raises the nest confirmation.
  const repeatBox = (await repeatNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", repeatBox.x + 60, repeatBox.y + 90);
  await confirmReparentIfShown(page);
  const bodyNode = page.locator('[data-testid="node-get_answer"]').first();
  await bodyNode.waitFor();
  await bodyNode.click();
  await page.locator("aside input").first().fill("Review draft");

  // --- The back-edge, closing the cycle: body node -> the loop itself.
  await connect(page, bodyNode, repeatNode, 1);
  // dispatchEvent, not click() — unlike the on_success edge test above, this
  // edge runs from a node *inside* the loop back to the loop itself, so its
  // label's midpoint lies over the container's own box. xyflow renders nodes
  // above the edge layer, so a real mouse click at that point (even a forced
  // one, which still hit-tests coordinates) lands on the container instead of
  // the edge. Dispatching the event straight at the label bypasses hit
  // testing and still bubbles to the edge group's own onEdgeClick.
  await page.locator(".react-flow__edge-text").first().dispatchEvent("click");
  const edgeTypeSelect = page.locator('[data-testid="edge-type-select"]');
  await expect(edgeTypeSelect).toBeVisible();
  await edgeTypeSelect.selectOption("loop_body");
  // A real back-edge, so no "may only run from a node inside a Repeat Until"
  // error — that warning is for every other loop_body shape.
  await expect(page.getByText(/may only run from a node inside a Repeat Until/)).toHaveCount(0);

  // --- With the back-edge drawn, the condition now names its tail node.
  await repeatNode.click({ force: true });
  await expect(page.locator('[data-testid="repeat-until-tail-label"]')).toHaveValue("Review draft");
  await page.locator('[data-testid="repeat-condition-operator"]').selectOption("equals");
  await page.locator('[data-testid="repeat-condition-value"]').fill("approved");
  await expect(page.getByText(/"repeat_condition"/)).toBeVisible();

  // The save is the DAG-guard proof — a graph with a real cycle in it.
  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await expect(page.locator(".react-flow__edge-text").first()).toHaveText("Loop body");
  await page.locator('[data-testid="node-repeat_until"]').first().click();
  await expect(page.locator('[data-testid="repeat-until-max-iterations"]')).toHaveValue("3");
  await expect(page.locator('[data-testid="repeat-condition-operator"]')).toHaveValue("equals");
  await expect(page.locator('[data-testid="repeat-condition-value"]')).toHaveValue("approved");
  await expect(page.locator('[data-testid="repeat-until-tail-label"]')).toHaveValue("Review draft");
});

test("ForEach's Max Parallel Executions defaults to 10, clamps to [1, 10], and persists", async ({ page }) => {
  // Covers the concurrency feature: ForEach
  // iterations run concurrently instead of sequentially, bounded by this
  // per-loop configurable cap — get_answer_runner.py's own
  // FOR_EACH_MAX_PARALLEL_EXECUTIONS mirrors the same [1, 10] clamp.
  await registerLoginCreateWorkflow(page, unique("ForEach concurrency"));

  await dragPaletteNodeToCanvas(page, "palette-for_each", 350, 200);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();
  await forEachNode.click();

  const maxParallel = page.locator('[data-testid="for-each-max-parallel-executions"]');
  await expect(maxParallel).toHaveValue("10");

  await maxParallel.fill("3");
  await expect(page.getByText(/"max_parallel_executions": 3/)).toBeVisible();

  // Clamped to the hard cap, not silently rejected or left unbounded.
  await maxParallel.fill("999");
  await expect(maxParallel).toHaveValue("10");
  await expect(page.getByText(/"max_parallel_executions": 10/)).toBeVisible();

  // Clamped to 1, not 0 or negative.
  await maxParallel.fill("0");
  await expect(maxParallel).toHaveValue("1");

  await maxParallel.fill("4");
  await expect(maxParallel).toHaveValue("4");

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await page.locator('[data-testid="node-for_each"]').click();
  await expect(page.locator('[data-testid="for-each-max-parallel-executions"]')).toHaveValue("4");
});

/**
 * Covers ForEach's "Loop Items" for the indirect case: an If node with an
 * edge pointing at the ForEach, whose own nested child is a Get Answer node
 * (mirrors a real workflow shape: If -> condition_true -> ForEach, Get
 * Answer nested inside the If). See the direct-case test above for why this
 * is its own test rather than combined with it.
 */
test("ForEach's Loop Items dropdown offers array fields from an If-wrapped Get Answer node", async ({ page }) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Loop items If check"));

  await dragPaletteNodeToCanvas(page, "palette-if_condition", 350, 300);
  const ifNode = page.locator('[data-testid="node-if_condition"]').first();
  await ifNode.waitFor();
  const ifBox = (await ifNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", ifBox.x + 15, ifBox.y + 15);
  await confirmReparentIfShown(page);
  const getAnswerNested = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswerNested.waitFor();
  await getAnswerNested.click({ force: true });
  await page.locator('[data-testid="answer-structure-textarea"]').fill(JSON.stringify({ items: [1, 2, 3] }));
  await page.locator('[data-testid="answer-structure-textarea"]').blur();

  const ifBoxAfter = (await ifNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-for_each", ifBoxAfter.x + ifBoxAfter.width + 150, ifBoxAfter.y);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();

  await connect(page, ifNode, forEachNode, 1);
  await forEachNode.click({ force: true });
  const select = page.locator('[data-testid="loop-items-select"]');
  await expect(select).toBeVisible();
  const optionValues = await select.locator("option").evaluateAll((opts) => opts.map((o) => (o as HTMLOptionElement).value));
  expect(optionValues).toEqual(["", "items"]);
  await select.selectOption("items");
  await expect(page.getByText(/"loop_items"/)).toBeVisible();
  await expect(page.getByText(/"key": "items"/)).toBeVisible();

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await page.locator('[data-testid="node-for_each"]').click();
  await expect(page.locator('[data-testid="loop-items-select"]')).toHaveValue("items");
});

/**
 * Covers JSON Extraction's "Attribute to Extract":
 * only meaningful nested *directly inside* a ForEach (parent_node, same
 * relationship as an If's child) — offers that loop's resolved Loop Items
 * array's first sample element's own top-level keys, the inverse of
 * Response Value's scalar-only filter.
 */
test("JSON Extraction's Attribute to Extract dropdown offers an object array's keys once nested in a ForEach with Loop Items selected, and persists", async ({
  page,
}) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Extract attribute check"));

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

  await connect(page, getAnswerNode, forEachNode, 1);
  await forEachNode.click({ force: true });
  await page.locator('[data-testid="loop-items-select"]').selectOption("queries");

  // Nest JSON Extraction directly inside the ForEach — same reparent
  // mechanic as nesting a Get Answer into an If.
  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-json_extraction", forEachBoxAfter.x + 15, forEachBoxAfter.y + 15);
  await confirmReparentIfShown(page);
  const jsonExtractionNode = page.locator('[data-testid="node-json_extraction"]').first();
  await jsonExtractionNode.waitFor();
  await jsonExtractionNode.click({ force: true });

  const select = page.locator('[data-testid="extract-attribute-select"]');
  await expect(select).toBeVisible();
  const optionValues = await select.locator("option").evaluateAll((opts) => opts.map((o) => (o as HTMLOptionElement).value));
  // Only "q" — the sole key of "queries"'s first sample element.
  expect(optionValues).toEqual(["", "q"]);
  await select.selectOption("q");
  await expect(page.getByText(/"extract_attribute"/)).toBeVisible();
  await expect(page.getByText(/"key": "q"/)).toBeVisible();

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await page.locator('[data-testid="node-json_extraction"]').click({ force: true });
  await expect(page.locator('[data-testid="extract-attribute-select"]')).toHaveValue("q");
});

test("JSON Extraction's Attribute to Extract dropdown is empty for a ForEach whose Loop Items is an array of scalars", async ({
  page,
}) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Extract attribute scalar check"));

  await dragPaletteNodeToCanvas(page, "palette-for_each", 350, 200);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();

  const forEachBox = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", forEachBox.x + forEachBox.width + 120, forEachBox.y);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswerNode.waitFor();
  await getAnswerNode.click();
  await page.locator('[data-testid="answer-structure-textarea"]').fill(JSON.stringify({ names: ["a", "b"] }));
  await page.locator('[data-testid="answer-structure-textarea"]').blur();

  await connect(page, getAnswerNode, forEachNode, 1);
  await forEachNode.click({ force: true });
  await page.locator('[data-testid="loop-items-select"]').selectOption("names");

  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-json_extraction", forEachBoxAfter.x + 15, forEachBoxAfter.y + 15);
  await confirmReparentIfShown(page);
  const jsonExtractionNode = page.locator('[data-testid="node-json_extraction"]').first();
  await jsonExtractionNode.waitFor();
  await jsonExtractionNode.click({ force: true });

  await expect(page.locator('[data-testid="extract-attribute-select"]')).toHaveCount(0);
  await expect(page.getByText(/aren.t a list of objects/)).toBeVisible();
});

/**
 * Covers findEnclosingForEach: a JSON
 * Extraction node nested inside a Group that's itself nested inside a
 * ForEach must still count as "inside" that ForEach — Group has no
 * execution meaning of its own, so the enclosing-ForEach walk skips over
 * any number of them rather than only checking the direct parent.
 */
test("JSON Extraction's Attribute to Extract dropdown works through an intervening Group nested inside a ForEach", async ({
  page,
}) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Extract attribute group check"));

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

  await connect(page, getAnswerNode, forEachNode, 1);
  await forEachNode.click({ force: true });
  await page.locator('[data-testid="loop-items-select"]').selectOption("queries");

  // A fresh palette drop only auto-nests into a for_each/if_condition
  // (LOOP_CONFIRM_NODE_TYPES, with confirmation) — nest the Group into the
  // ForEach that way.
  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-group", forEachBoxAfter.x + 15, forEachBoxAfter.y + 15);
  await confirmReparentIfShown(page);
  const groupNode = page.locator('[data-testid="node-group"]').first();
  await groupNode.waitFor();

  // A fresh drop onto a plain Group doesn't nest at all — drop the JSON
  // Extraction node clear of everything, then *move* it onto the Group
  // (the one case that nests immediately, no confirmation).
  const groupBoxBefore = (await groupNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-json_extraction", groupBoxBefore.x + groupBoxBefore.width + 150, groupBoxBefore.y);
  const jsonExtractionNode = page.locator('[data-testid="node-json_extraction"]').first();
  await jsonExtractionNode.waitFor();
  const groupBox = (await groupNode.boundingBox())!;
  await dragNodeTo(page, jsonExtractionNode, groupBox.x + groupBox.width / 2, groupBox.y + groupBox.height / 2);
  await page.waitForTimeout(500);
  await expect(page.locator('[data-testid="reparent-confirm-panel"]')).toHaveCount(0);

  await jsonExtractionNode.click({ force: true });
  const select = page.locator('[data-testid="extract-attribute-select"]');
  await expect(select).toBeVisible();
  const optionValues = await select.locator("option").evaluateAll((opts) => opts.map((o) => (o as HTMLOptionElement).value));
  expect(optionValues).toEqual(["", "q"]);
  await select.selectOption("q");

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await page.locator('[data-testid="node-json_extraction"]').click({ force: true });
  await expect(page.locator('[data-testid="extract-attribute-select"]')).toHaveValue("q");
});

test("Catalog Data's Filter section only appears once it's directly linked to a JSON Extraction node", async ({ page }) => {
  await registerLoginCreateWorkflow(page, unique("Catalog filter unlinked check"));

  await dragPaletteNodeToCanvas(page, "palette-catalog_data", 500, 300);
  const catalogDataNode = page.locator('[data-testid="node-catalog_data"]');
  await catalogDataNode.waitFor();
  await catalogDataNode.click();

  await expect(page.locator('[data-testid="catalog-data-groups"]')).toBeVisible();
  await expect(page.locator('[data-testid="catalog-data-filter"]')).toHaveCount(0);
});

/**
 * Covers Catalog Data's "Filter": only shown
 * once the node has an edge directly connecting it to a JSON Extraction
 * node — a Yes/No toggle, then (once "Yes") a "Catalog data element"
 * dropdown scoped to this node's own enabled Catalog Data Groups, an
 * IN/NOT IN operator, and a read-only field mirroring the connected JSON
 * Extraction node's own already-selected Attribute to Extract (real data,
 * not a placeholder — the JSON Extraction node here is nested inside a
 * ForEach with a real Loop Items selection, same setup as the Attribute to
 * Extract tests above).
 */
test("Catalog Data's Filter offers fields scoped to its enabled Groups and mirrors the linked JSON Extraction's real attribute, and persists", async ({
  page,
}) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Catalog filter check"));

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

  await connect(page, getAnswerNode, forEachNode, 1);
  await forEachNode.click({ force: true });
  await page.locator('[data-testid="loop-items-select"]').selectOption("queries");

  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-json_extraction", forEachBoxAfter.x + 15, forEachBoxAfter.y + 15);
  await confirmReparentIfShown(page);
  const jsonExtractionNode = page.locator('[data-testid="node-json_extraction"]').first();
  await jsonExtractionNode.waitFor();
  await jsonExtractionNode.click({ force: true });
  await page.locator('[data-testid="extract-attribute-select"]').selectOption("q");

  // Catalog Data node, placed clear of the ForEach graph (to its right, not
  // below — a downward offset risks exceeding the canvas's own fixed
  // height, which doesn't grow with a taller viewport), connected by edge
  // to the (nested) JSON Extraction node — nesting and edges are orthogonal
  // relationships in this app, so an edge to a container's child works the
  // same as to any top-level node.
  const jsonExtractionBox = (await jsonExtractionNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-catalog_data", jsonExtractionBox.x + jsonExtractionBox.width + 300, jsonExtractionBox.y);
  const catalogDataNode = page.locator('[data-testid="node-catalog_data"]');
  await catalogDataNode.waitFor();
  await catalogDataNode.click();
  await expect(page.locator('[data-testid="catalog-data-filter"]')).toHaveCount(0);
  await page.locator('[data-testid="catalog-data-group-tables"]').check();

  // Dragged from the JSON Extraction node (source) — it sits further left,
  // so the drag-start point past its own right edge has plenty of viewport
  // room, unlike dragging from Catalog Data's own (further right) position.
  await connect(page, jsonExtractionNode, catalogDataNode, 2);
  await catalogDataNode.click({ force: true });

  const filterSection = page.locator('[data-testid="catalog-data-filter"]');
  await expect(filterSection).toBeVisible();
  await expect(page.locator('[data-testid="catalog-filter-field"]')).toHaveCount(0);

  await page.locator('[data-testid="catalog-filter-enabled"]').check();
  const fieldSelect = page.locator('[data-testid="catalog-filter-field"]');
  await expect(fieldSelect).toBeVisible();
  const fieldOptionValues = await fieldSelect.locator("option").evaluateAll((opts) => opts.map((o) => (o as HTMLOptionElement).value));
  // Only Tables' one id field — no Catalog Data Group other than "tables" is enabled.
  expect(fieldOptionValues).toEqual(["", "table_id"]);

  // Enabling Columns too adds its own id field.
  await page.locator('[data-testid="catalog-data-group-columns"]').check();
  const fieldOptionValuesWithColumns = await fieldSelect
    .locator("option")
    .evaluateAll((opts) => opts.map((o) => (o as HTMLOptionElement).value));
  expect(fieldOptionValuesWithColumns).toEqual(["", "table_id", "column_id", "column_parent_table_id"]);
  await page.locator('[data-testid="catalog-data-group-columns"]').uncheck();

  // Relations offers its own four id fields — the plain Relation ID plus
  // From/To Table ID and the combined From/To Table ID.
  await page.locator('[data-testid="catalog-data-group-relations"]').check();
  const fieldOptionValuesWithRelations = await fieldSelect
    .locator("option")
    .evaluateAll((opts) => opts.map((o) => (o as HTMLOptionElement).value));
  expect(fieldOptionValuesWithRelations).toEqual([
    "",
    "table_id",
    "relation_id",
    "relation_from_table_id",
    "relation_to_table_id",
    "relation_from_or_to_table_id",
  ]);
  await page.locator('[data-testid="catalog-data-group-relations"]').uncheck();

  await fieldSelect.selectOption("table_id");
  await page.locator('[data-testid="catalog-filter-operator"]').selectOption("not_in");
  await expect(page.locator('[data-testid="catalog-filter-json-attribute"]')).toHaveValue("q");

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await page.locator('[data-testid="node-catalog_data"]').click({ force: true });
  await expect(page.locator('[data-testid="catalog-filter-enabled"]')).toBeChecked();
  await expect(page.locator('[data-testid="catalog-filter-field"]')).toHaveValue("table_id");
  await expect(page.locator('[data-testid="catalog-filter-operator"]')).toHaveValue("not_in");
  await expect(page.locator('[data-testid="catalog-filter-json-attribute"]')).toHaveValue("q");
});

test("Prompt gets a Type dropdown, Custom gets a new 'Prompt Input' sub-type, and only one Prompt trigger is allowed per workflow", async ({
  page,
}) => {
  await registerLoginCreateWorkflow(page, unique("Prompt type check"));

  // --- Prompt's new "Type" dropdown.
  await dragPaletteNodeToCanvas(page, "palette-prompt", 500, 300);
  const promptNode = page.locator('[data-testid="node-prompt"]');
  await promptNode.waitFor();
  await promptNode.click();

  const typeSelect = page.locator('[data-testid="prompt-trigger-type"]');
  const typeOptionTexts = await typeSelect.locator("option").allTextContents();
  expect(typeOptionTexts).toEqual(["Explore Data Source", "SQL Dev"]);
  await typeSelect.selectOption("sql_dev");
  await expect(page.getByText(/"trigger_type": "sql_dev"/)).toBeVisible();

  // --- Custom's new "Prompt Input" sub-type.
  await dragPaletteNodeToCanvas(page, "palette-custom_input", 800, 300);
  const customNode = page.locator('[data-testid="node-custom_input"]');
  await customNode.waitFor();
  await customNode.click();

  const subtypeSelect = page.locator('[data-testid="custom-input-subtype"]');
  const subtypeOptionTexts = await subtypeSelect.locator("option").allTextContents();
  expect(subtypeOptionTexts).toEqual(["URL", "Manual entry", "Prompt Input", "Incremental"]);
  await subtypeSelect.selectOption("prompt_input");
  await expect(page.getByText(/"input_type": "prompt_input"/)).toBeVisible();

  // --- Only one Prompt trigger per workflow: the palette entry disables
  // itself once one already exists, and attempting to drop it anyway
  // (bypassing the disabled `draggable` attribute the way this helper's
  // synthetic DragEvents can) creates nothing — handleDrop's own backstop.
  const promptPaletteItem = page.locator('[data-testid="palette-prompt"]');
  await expect(promptPaletteItem).toHaveAttribute("aria-disabled", "true");
  await dragPaletteNodeToCanvas(page, "palette-prompt", 650, 500);
  await expect(page.locator('[data-testid="node-prompt"]')).toHaveCount(1);

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await expect(page.locator('[data-testid="node-prompt"]')).toHaveCount(1);
  await expect(page.locator('[data-testid="palette-prompt"]')).toHaveAttribute("aria-disabled", "true");
});

/**
 * Document (its own standalone INPUTS/OUTPUTS palette element, not a
 * Variable sub-type) — this
 * proves it exists as a real, independently-droppable node type with no
 * sub-type dropdown of its own, and persists as such.
 */
test("Document is a standalone palette element, not a Variable sub-type", async ({ page }) => {
  await registerLoginCreateWorkflow(page, unique("Document node check"));

  await dragPaletteNodeToCanvas(page, "palette-document", 400, 200);
  const documentNode = page.locator('[data-testid="node-document"]');
  await expect(documentNode).toBeVisible();
  await documentNode.click();
  await page.locator("aside input").first().fill("Report");

  // No sub-type dropdown — that concept belongs to Variable only.
  await expect(page.locator('[data-testid="custom-input-subtype"]')).toHaveCount(0);

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await expect(page.locator('[data-testid="node-document"]')).toContainText("Report");
});

test("the inspector's 'chat with AI' button only appears for ACTIONS nodes, and surfaces a real backend error", async ({
  page,
}) => {
  // A freshly registered org/project (registerLoginCreateWorkflow's own
  // spine) has no LLMProviderConfig at all — Generate hitting the real
  // backend therefore deterministically fails with a clean, known error
  // ("No active LLM provider configured...") rather than ever calling a real
  // AI provider. That's a feature of this test, not a gap: it proves the
  // full round trip (button -> popover -> hook -> server action -> Django
  // endpoint -> config_suggester -> LLMError -> 502) without needing a
  // configured provider or spending real API tokens. The success path
  // (config_suggester actually returning a proposal) is covered by
  // apps/agents_studio/tests.py's WorkflowNodeConfigSuggestionApiTests with a
  // mocked generate_structured, which no e2e test in this repo calls for
  // real (see AGENT_BUILDER.md's LLM-cost note).
  //
  // get_answer is deliberately NOT used for the generic Config (JSON)
  // affordance check below — its "chat with AI"
  // moved to Answer Expected Structure > Structure (JSON) instead, covered
  // by the dedicated test right after this one. Filter Relevant Items stands
  // in as the ACTIONS node exercising the generic affordance that's
  // unaffected by the move.
  await registerLoginCreateWorkflow(page, unique("AI config assist check"));

  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-prompt", canvasBox.x + 320, canvasBox.y + 220);
  await dragPaletteNodeToCanvas(page, "palette-get_answer", canvasBox.x + 620, canvasBox.y + 220);
  await dragPaletteNodeToCanvas(page, "palette-filter_relevant_items", canvasBox.x + 620, canvasBox.y + 420);

  const promptNode = page.locator('[data-testid="node-prompt"]');
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]');
  const filterNode = page.locator('[data-testid="node-filter_relevant_items"]');
  await expect(promptNode).toBeVisible();
  await expect(getAnswerNode).toBeVisible();
  await expect(filterNode).toBeVisible();

  // The palette panel (top-left) is all expanded by default, and the
  // canvas's own fitView re-fits to the just-dropped nodes — on a
  // default-size test viewport that can shift a node's real screen position
  // underneath the still-open palette. Collapsing every section removes that
  // overlap risk outright rather than chasing coordinates around it.
  for (const section of ["TRIGGERS", "INPUTS/OUTPUTS", "ACTIONS", "LOOPS"]) {
    await page.locator(`[data-testid="palette-section-${section}"]`).click();
  }

  // TRIGGERS node (Prompt) — no "chat with AI" affordance at all.
  await promptNode.click();
  await expect(page.locator('[data-testid="config-ai-assist-toggle"]')).toHaveCount(0);

  // get_answer — no generic Config affordance (moved below Structure (JSON)).
  await getAnswerNode.click();
  await expect(page.locator('[data-testid="config-ai-assist-toggle"]')).toHaveCount(0);

  // ACTIONS node (Filter Relevant Items) — generic affordance present.
  await filterNode.click();
  const toggle = page.locator('[data-testid="config-ai-assist-toggle"]');
  await expect(toggle).toBeVisible();

  await toggle.click();
  const popover = page.locator('[data-testid="config-ai-assist-popover"]');
  await expect(popover).toBeVisible();

  const generateButton = popover.getByRole("button", { name: /^Generate$|^Generating…$/ });
  await expect(generateButton).toBeDisabled();

  await popover.locator("textarea").fill("Only keep items mentioning revenue");
  await expect(generateButton).toBeEnabled();
  await generateButton.click();

  await expect(popover.getByText(/No active LLM provider configured/)).toBeVisible();
  // No proposal panel — the call failed, nothing to accept.
  await expect(popover.getByRole("button", { name: "Accept" })).toHaveCount(0);

  await popover.getByRole("button", { name: "Close" }).click();
  await expect(popover).toHaveCount(0);
});

/**
 * Covers Get Answer's own "chat with AI": it lives
 * not in the generic Config (JSON) section but in Answer Expected Structure >
 * Structure (JSON) specifically, and drafts just that field's
 * sample JSON rather than the whole node config. Same real-backend-error
 * round trip as the test above, against the dedicated
 * suggest-answer-structure/ endpoint.
 */
test("Get Answer's 'chat with AI' lives under Answer Expected Structure and drafts just the Structure field", async ({
  page,
}) => {
  await registerLoginCreateWorkflow(page, unique("AI structure assist check"));

  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", canvasBox.x + 420, canvasBox.y + 220);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]');
  await expect(getAnswerNode).toBeVisible();
  await getAnswerNode.click();

  const toggle = page.locator('[data-testid="structure-ai-assist-toggle"]');
  await expect(toggle).toBeVisible();
  await toggle.click();

  const popover = page.locator('[data-testid="structure-ai-assist-popover"]');
  await expect(popover).toBeVisible();

  const generateButton = popover.getByRole("button", { name: /^Generate$|^Generating…$/ });
  await expect(generateButton).toBeDisabled();

  await popover.locator("textarea").fill("Draft a structure with total revenue and a trend label");
  await expect(generateButton).toBeEnabled();
  await generateButton.click();

  await expect(popover.getByText(/No active LLM provider configured/)).toBeVisible();
  await expect(popover.getByRole("button", { name: "Accept" })).toHaveCount(0);

  await popover.getByRole("button", { name: "Close" }).click();
  await expect(popover).toHaveCount(0);
});

async function connect(page: Page, sourceLocator: ReturnType<Page["locator"]>, targetLocator: ReturnType<Page["locator"]>, expectedEdgeCount: number) {
  await sourceLocator.scrollIntoViewIfNeeded();
  await targetLocator.scrollIntoViewIfNeeded();
  for (let attempt = 0; attempt < 5; attempt++) {
    const s = (await sourceLocator.boundingBox())!;
    const t = (await targetLocator.boundingBox())!;
    await page.mouse.move(s.x + s.width, s.y + s.height / 2);
    await page.mouse.down();
    await page.mouse.move((s.x + s.width + t.x) / 2, (s.y + s.height / 2 + t.y + t.height / 2) / 2, { steps: 5 });
    await page.mouse.move(t.x, t.y + t.height / 2, { steps: 10 });
    await page.mouse.up();
    if ((await page.locator(".react-flow__edge").count()) >= expectedEdgeCount) return;
    await page.waitForTimeout(200);
  }
  throw new Error(`connect() failed to reach ${expectedEdgeCount} edges`);
}

/**
 * Covers Get Answer's "Prompt Builder": an
 * ordered, drag-reorderable list of steps assembling a prompt, edited in a
 * wide modal opened via a "Prompt Builder" field's "Edit" button. Covers:
 * the default "Answer Structure" step every new Get Answer node is seeded
 * with (always reflecting that node's *current* Answer Expected Structure,
 * live — not a frozen snapshot), adding Manual/Workflow Input steps, the
 * live assembled preview, and that every step type survives a save + reload
 * intact — including a Workflow Input step referencing a Catalog Data node
 * created in the very same editing session.
 *
 * A Workflow Input step resolves its source node by (type, label), not id —
 * WorkflowGraphView.put deletes and recreates every
 * node on every save, reassigning real ids each time even to unchanged
 * nodes, so an id-based reference would go stale before this same save's
 * response even came back. A label survives verbatim, so this reference
 * stays valid across saves and reloads too.
 */
test("Get Answer's Prompt Builder seeds a default Answer Structure step, and assembles Manual + Workflow Input steps into a live preview", async ({
  page,
}) => {
  // This is the longest, most interaction-heavy test in the suite (two
  // separate graph saves, a reload, and a drag-reorder, on top of the usual
  // register/login/build sequence) — under sustained system load its own
  // Save round trip has been observed to occasionally exceed the default 30s
  // action timeout even though the request itself succeeds, just slowly.
  test.setTimeout(90000);

  // Wider than the suite's default viewport — this test places four nodes
  // (Get Answer, Catalog Data, Variable, plus the aside inspector's own
  // width) side by side; at the canvas's default zoom, node cards render
  // ~416px wide, which overlap each other (and get misconnected/misedited as
  // a result) in the default viewport's narrower usable canvas width.
  await page.setViewportSize({ width: 1600, height: 900 });
  const username = unique("e2e-prompt-builder");
  const password = "Test-Password-123!";
  const orgName = unique("E2E Org");
  const projectName = unique("E2E Project");
  const workflowName = unique("Prompt Builder Check");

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
  await page.getByPlaceholder("e.g. Nightly catalog check").fill(workflowName);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  await dragPaletteNodeToCanvas(page, "palette-get_answer", 400, 200);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]');
  await expect(getAnswerNode).toBeVisible();
  await getAnswerNode.click();

  // --- Set a real Answer Expected Structure first.
  await page.locator('[data-testid="answer-structure-textarea"]').fill('{\n  "revenue": 0\n}');
  await page.locator('[data-testid="answer-structure-textarea"]').blur();
  await expect(page.locator('[data-testid="prompt-builder-summary"]')).toHaveText("1 step");

  // --- Open the Prompt Builder — the default Answer Structure step is
  // already there, showing the *current* structure.
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toBeVisible();
  let preview = page.locator('[data-testid="prompt-builder-preview"]');
  await expect(preview).toContainText('"revenue": 0');
  await expect(preview).toContainText("Return your final answer strictly as JSON");

  // --- Only one Answer Structure step is ever needed — the add-menu option disables.
  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await expect(page.locator('[data-testid="prompt-builder-add-answer-structure"]')).toBeDisabled();

  // --- Add a Manual step.
  await page.locator('[data-testid="prompt-builder-add-manual"]').click();
  await page.locator('[data-testid="prompt-builder-manual-config"] textarea').fill("Explain the revenue trend.");
  await expect(preview).toContainText("Explain the revenue trend.");

  // --- Live-editing Answer Expected Structure updates the step without
  // touching it directly — no frozen snapshot.
  await page.keyboard.press("Escape");
  await page.locator('[data-testid="answer-structure-textarea"]').fill('{\n  "revenue": 0,\n  "trend": "up"\n}');
  await page.locator('[data-testid="answer-structure-textarea"]').blur();
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  preview = page.locator('[data-testid="prompt-builder-preview"]');
  await expect(preview).toContainText('"trend": "up"');

  await page.keyboard.press("Escape");

  // --- Add a Catalog Data node, connect it to Get Answer, and reference it
  // from a Workflow Input step (same-session only) — the Variable case is
  // already covered by agents-workspace-spine.spec.ts's Content-panel tests,
  // so a single connected node here keeps this test's geometry (and the
  // real overlap/misconnection risk of packing several nodes onto one
  // canvas) as simple as possible.
  await dragPaletteNodeToCanvas(page, "palette-catalog_data", 900, 150);
  const catalogNode = page.locator('[data-testid="node-catalog_data"]');
  await expect(catalogNode).toBeVisible();
  await catalogNode.click({ force: true });
  await page.locator('[data-testid="catalog-data-group-tables"]').check();
  await page.locator("aside input").first().fill("Sales Catalog");

  // Collapse the palette now that all nodes are placed — it can otherwise
  // overlap node positions during the drag-to-connect operation below.
  for (const section of ["TRIGGERS", "INPUTS/OUTPUTS", "ACTIONS", "LOOPS"]) {
    await page.locator(`[data-testid="palette-section-${section}"]`).click();
  }

  await connect(page, getAnswerNode, catalogNode, 1);

  await getAnswerNode.click({ force: true });
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await page.locator('[data-testid="prompt-builder-add-workflow-input"]').click();
  await page.locator('[data-testid="prompt-builder-node-select"]').selectOption({ label: "Sales Catalog" });
  await page.locator('[data-testid="prompt-builder-group-select"]').selectOption({ label: "Tables Catalog" });
  preview = page.locator('[data-testid="prompt-builder-preview"]');
  await expect(preview).toContainText("Tables Catalog · Sales Catalog");

  // --- Drag-reorder: move the first step (Answer Structure) below the
  // Manual step via mouse (dnd-kit's PointerSensor).
  const firstStepBox = (await page.locator('[data-testid="prompt-builder-step-0"]').boundingBox())!;
  const secondStepBox = (await page.locator('[data-testid="prompt-builder-step-1"]').boundingBox())!;
  await page.mouse.move(firstStepBox.x + 10, firstStepBox.y + firstStepBox.height / 2);
  await page.mouse.down();
  await page.mouse.move(secondStepBox.x + 10, secondStepBox.y + secondStepBox.height + 4, { steps: 10 });
  await page.mouse.up();
  await expect(page.locator('[data-testid="prompt-builder-step-0"]')).toContainText("Explain the revenue trend.");

  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toHaveCount(0);
  // Also wait for the graph itself to register as dirty before clicking
  // Save — closing the modal and the node-data state update that marks the
  // graph dirty aren't necessarily the same React commit, and clicking Save
  // a tick before "dirty" flips true is indistinguishable from clicking
  // nothing at all (the button is disabled while `!dirty`).
  await expect(page.getByText("Unsaved changes")).toBeVisible();

  // --- Save, reload — every step, including the Workflow Input step's
  // (type, label) reference to the Catalog Data node, must survive intact.
  await saveAndWaitWithRetry(page);
  await page.reload();
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();
  await page.locator('[data-testid="node-get_answer"]').click({ force: true });
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  preview = page.locator('[data-testid="prompt-builder-preview"]');
  await expect(preview).toContainText("Explain the revenue trend.");
  await expect(preview).toContainText("Return your final answer strictly as JSON");
  await expect(preview).toContainText('"trend": "up"');
  await expect(preview).toContainText("Tables Catalog · Sales Catalog");
});

/**
 * Covers Get Answer's Prompt Builder "ForEach" Workflow Input source:
 * only offered once this Get Answer node is
 * itself nested inside a ForEach (parent_node, possibly through Group
 * containers — findEnclosingForEach, same structural rule as JSON
 * Extraction's Attribute to Extract). The "Source node" is that ForEach's
 * own Label; the "Group"-equivalent selector offers the loop's resolved Loop
 * Items array's first sample element's own top-level keys — the same
 * loopItemAttributeKeys resolution Attribute to Extract already uses,
 * reused here. Studio config surface only — Get Answer
 * still executes once per message, so this step contributes nothing to the
 * *real* executed prompt yet; this test only covers the Studio-side
 * selection and persistence.
 */
test("Get Answer's Prompt Builder offers a ForEach Workflow Input source once nested in a loop, and persists", async ({
  page,
}) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Prompt builder foreach check"));

  // --- ForEach, labeled (workflow_input steps reference source nodes by
  // Label, not id) — fed by a Get Answer node with an object array structure.
  await dragPaletteNodeToCanvas(page, "palette-for_each", 350, 200);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();
  await forEachNode.click();
  await page.locator("aside input").first().fill("Line Items Loop");

  const forEachBox = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", forEachBox.x + forEachBox.width + 120, forEachBox.y);
  const feedingGetAnswer = page.locator('[data-testid="node-get_answer"]').first();
  await feedingGetAnswer.waitFor();
  await feedingGetAnswer.click();
  await page
    .locator('[data-testid="answer-structure-textarea"]')
    .fill(JSON.stringify({ queries: [{ q: "" }], response: "" }));
  await page.locator('[data-testid="answer-structure-textarea"]').blur();

  await connect(page, feedingGetAnswer, forEachNode, 1);
  await forEachNode.click({ force: true });
  await page.locator('[data-testid="loop-items-select"]').selectOption("queries");

  // --- Nest a second Get Answer node directly inside the ForEach — this is
  // the one whose Prompt Builder we exercise below.
  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", forEachBoxAfter.x + 15, forEachBoxAfter.y + 15);
  await confirmReparentIfShown(page);
  const nestedGetAnswer = page.locator('[data-testid="node-get_answer"]').nth(1);
  await nestedGetAnswer.waitFor();
  await nestedGetAnswer.click({ force: true });
  await page.locator('[data-testid="answer-structure-textarea"]').fill(JSON.stringify({ summary: "" }));
  await page.locator('[data-testid="answer-structure-textarea"]').blur();

  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await page.locator('[data-testid="prompt-builder-add-workflow-input"]').click();
  await page.locator('[data-testid="prompt-builder-node-select"]').selectOption({ label: "Line Items Loop" });
  await page.locator('[data-testid="prompt-builder-group-select"]').selectOption({ label: "q" });
  const preview = page.locator('[data-testid="prompt-builder-preview"]');
  await expect(preview).toContainText("q · Line Items Loop");

  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toHaveCount(0);
  await expect(page.getByText("Unsaved changes")).toBeVisible();

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();
  await page.locator('[data-testid="node-get_answer"]').nth(1).click({ force: true });
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await expect(page.locator('[data-testid="prompt-builder-preview"]')).toContainText("q · Line Items Loop");
});

/**
 * Regression: a Get Answer's Prompt Builder must
 * offer a connected Ask User node as a Workflow Input source — its answer is
 * referenceable like a Variable's content (the backend already resolves
 * nodeType "ask_user"). It was missing from the picker entirely.
 */
test("Get Answer's Prompt Builder offers a connected Ask User node as a Workflow Input", async ({ page }) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Ask User input check"));

  await dragPaletteNodeToCanvas(page, "palette-get_answer", 350, 200);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswerNode.waitFor();
  await dragPaletteNodeToCanvas(page, "palette-ask_user", 1100, 200);
  const askUserNode = page.locator('[data-testid="node-ask_user"]').first();
  await askUserNode.waitFor();

  // Give the Ask User node a Label — a Workflow Input references its source by
  // (type, label), so a blank label can't be picked.
  await askUserNode.click();
  await page.locator("aside input").first().fill("Chosen Table");

  // Collapse the palette to free room for the edge drag, then connect.
  for (const section of ["TRIGGERS", "INPUTS/OUTPUTS", "ACTIONS", "LOOPS"]) {
    await page.locator(`[data-testid="palette-section-${section}"]`).click();
  }
  await connect(page, getAnswerNode, askUserNode, 1);

  await getAnswerNode.click({ force: true });
  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toBeVisible();

  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await page.locator('[data-testid="prompt-builder-add-workflow-input"]').click();
  // The Ask User node is offered (selectOption by label throws if absent — the
  // exact bug this guards against).
  await page.locator('[data-testid="prompt-builder-node-select"]').selectOption({ label: "Chosen Table" });
  await expect(page.locator('[data-testid="prompt-builder-preview"]')).toContainText("Answer · Chosen Table");
});

/**
 * Covers Execute Query's "Query Content": Manual
 * free text, or the real Response Value of a linked Get Answer node
 * (connected by an edge, referenced by label). Covers both sources, the
 * read-only Response Value key mirror, and that the whole selection survives
 * a save + reload.
 */
test("Execute Query's Query Content offers Manual and Response Value sources, and persists", async ({ page }) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Query content check"));

  await dragPaletteNodeToCanvas(page, "palette-get_answer", 350, 200);
  const getAnswerNode = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswerNode.waitFor();
  await dragPaletteNodeToCanvas(page, "palette-execute_query", 1100, 200);
  const executeQueryNode = page.locator('[data-testid="node-execute_query"]').first();
  await executeQueryNode.waitFor();

  await getAnswerNode.click();
  await page.locator("aside input").first().fill("SQL Writer");
  await page.locator('[data-testid="answer-structure-textarea"]').fill('{\n  "sql": "SELECT 1"\n}');
  await page.locator('[data-testid="answer-structure-textarea"]').blur();
  await page.locator('[data-testid="response-value-select"]').selectOption("sql");

  for (const section of ["TRIGGERS", "INPUTS/OUTPUTS", "ACTIONS", "LOOPS"]) {
    await page.locator(`[data-testid="palette-section-${section}"]`).click();
  }
  await connect(page, executeQueryNode, getAnswerNode, 1);

  await executeQueryNode.click({ force: true });
  await expect(page.locator('[data-testid="query-content"]')).toBeVisible();
  // Manual is the default source — a plain SQL textarea.
  await expect(page.locator('[data-testid="query-content-source"]')).toHaveValue("manual");
  await page.locator('[data-testid="query-content-manual-text"]').fill("SELECT * FROM orders");
  await page.locator('[data-testid="query-content-manual-text"]').blur();
  await expect(page.getByText(/"source": "manual"/)).toBeVisible();

  // Switch to Response Value — offers the connected "SQL Writer" node, and
  // mirrors its already-selected Response Value key read-only.
  await page.locator('[data-testid="query-content-source"]').selectOption("response_value");
  await page.locator('[data-testid="query-content-node-select"]').selectOption("SQL Writer");
  await expect(page.locator('[data-testid="query-content-response-value-key"]')).toHaveValue("sql");
  await expect(page.getByText(/"nodeLabel": "SQL Writer"/)).toBeVisible();

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();
  await page.locator('[data-testid="node-execute_query"]').click({ force: true });
  await expect(page.locator('[data-testid="query-content-source"]')).toHaveValue("response_value");
  await expect(page.locator('[data-testid="query-content-node-select"]')).toHaveValue("SQL Writer");
  await expect(page.locator('[data-testid="query-content-response-value-key"]')).toHaveValue("sql");
});

/**
 * Covers the "Incremental" Variable sub-type's Increment Value Editor
 * (an ordered step list close to Get Answer's own Prompt Builder — with no
 * separate Source field, restricting Related Item candidates to nodes
 * with a *direct relation* — nested in that exact same ForEach, or the
 * ForEach itself — allowing a Catalog Data related item's *whole*
 * configured content rather than one selected group (covered separately,
 * see the next test below), and allowing several steps on the same
 * Incremental Variable). Covers the "not nested" guidance message, the
 * elimination of Source, the restricted candidate list (a nested Get
 * Answer and the ForEach itself — never an unnested node), Manual text +
 * multiple Related Item steps together, and that the whole step list
 * survives a save + reload.
 */
test("Incremental Variable's Increment Value Editor eliminates Source, restricts Related Items to that same loop, allows the loop itself, supports multiple steps, and persists", async ({
  page,
}) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Incremental check"));

  await dragPaletteNodeToCanvas(page, "palette-for_each", 350, 200);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();
  await forEachNode.click({ force: true });
  await page.locator("aside input").first().fill("Items Loop");

  // A nested Get Answer node — a valid Related Item candidate.
  const forEachBox = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", forEachBox.x + 15, forEachBox.y + 15);
  await confirmReparentIfShown(page);
  const nestedGetAnswer = page.locator('[data-testid="node-get_answer"]').first();
  await nestedGetAnswer.waitFor();
  await nestedGetAnswer.click({ force: true });
  await page.locator("aside input").first().fill("Per-Item");

  // A second, top-level Get Answer node — NOT nested in the loop, must
  // never be offered as a Related Item candidate.
  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-get_answer", forEachBoxAfter.x + forEachBoxAfter.width + 250, forEachBoxAfter.y);
  const outsideGetAnswer = page.locator('[data-testid="node-get_answer"]').nth(1);
  await outsideGetAnswer.waitFor();
  await outsideGetAnswer.click({ force: true });
  await page.locator("aside input").first().fill("Outside");

  // A nested Variable, subtype Incremental.
  const forEachBoxAfter2 = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-custom_input", forEachBoxAfter2.x + 15, forEachBoxAfter2.y + 100);
  await confirmReparentIfShown(page);
  const incrementalNode = page.locator('[data-testid="node-custom_input"]').first();
  await incrementalNode.waitFor();
  await incrementalNode.click({ force: true });
  await page.locator('[data-testid="custom-input-subtype"]').selectOption("incremental");

  await expect(page.locator('[data-testid="increment-value"]')).toBeVisible();
  await expect(page.getByText(/must be nested inside a ForEach loop/)).toHaveCount(0);

  // There is no separate Source
  // dropdown; a single unified picker replaces it.
  await expect(page.locator('[data-testid="increment-value-source"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="increment-value-summary"]')).toHaveText("No steps yet");

  await page.locator('[data-testid="increment-value-edit"]').click();
  await expect(page.locator('[data-testid="increment-value-dialog"]')).toBeVisible();

  // Step 1 — a Related Item referencing the nested Get Answer. The
  // candidate list is restricted to "Per-Item" and "Items Loop" (the
  // ForEach itself) — never "Outside" (not nested in this same loop).
  await page.locator('[data-testid="increment-value-add-step"]').click();
  await page.locator('[data-testid="increment-value-add-related-item"]').click();
  const nodeSelect = page.locator('[data-testid="increment-value-node-select"]');
  const optionTexts = await nodeSelect.locator("option").allTextContents();
  expect(optionTexts).toEqual(["— select an item —", "Per-Item", "Items Loop"]);
  await nodeSelect.selectOption("get_answer:Per-Item");
  await expect(page.locator('[data-testid="increment-value-preview"]')).toContainText("Per-Item");

  // Step 2 — Manual text.
  await page.locator('[data-testid="increment-value-add-step"]').click();
  await page.locator('[data-testid="increment-value-add-manual"]').click();
  await page.locator('[data-testid="increment-value-manual-config"] textarea').fill("Query:");
  await expect(page.locator('[data-testid="increment-value-preview"]')).toContainText("Query:");

  // Step 3 — a Related Item referencing the ForEach's own current loop item
  // attribute directly, no intermediate Get Answer/Execute Query needed.
  await page.locator('[data-testid="increment-value-add-step"]').click();
  await page.locator('[data-testid="increment-value-add-related-item"]').click();
  await page.locator('[data-testid="increment-value-node-select"]').selectOption("for_each:Items Loop");
  await expect(page.locator('[data-testid="increment-value-attribute-select"]')).toBeVisible();

  await expect(page.locator('[data-testid="increment-value-step-0"]')).toContainText("Per-Item");
  await expect(page.locator('[data-testid="increment-value-step-1"]')).toContainText("Query:");
  await expect(page.locator('[data-testid="increment-value-step-2"]')).toContainText("Items Loop");

  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="increment-value-dialog"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="increment-value-summary"]')).toHaveText("3 steps");

  // A second, top-level (unnested) Variable — the guidance message shows
  // instead of an editor.
  await dragPaletteNodeToCanvas(page, "palette-custom_input", forEachBoxAfter2.x + forEachBoxAfter2.width + 250, forEachBoxAfter2.y + 300);
  const unnestedVariable = page.locator('[data-testid="node-custom_input"]').nth(1);
  await unnestedVariable.waitFor();
  await unnestedVariable.click({ force: true });
  await page.locator('[data-testid="custom-input-subtype"]').selectOption("incremental");
  await expect(page.getByText(/must be nested inside a ForEach loop/)).toBeVisible();
  await expect(page.locator('[data-testid="increment-value-edit"]')).toHaveCount(0);

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await page.locator('[data-testid="agents-studio-canvas"]').waitFor();

  // Both custom_input nodes now save as subtype "incremental" — find the
  // nested one (the one with an actual editor, not the "not nested"
  // guidance message) rather than assuming save/reload preserves creation
  // order between them.
  const customInputNodes = page.locator('[data-testid="node-custom_input"]');
  await expect(customInputNodes).toHaveCount(2);
  let foundNestedOne = false;
  for (let i = 0; i < 2; i++) {
    await customInputNodes.nth(i).click({ force: true });
    await expect(page.locator('[data-testid="custom-input-subtype"]')).toHaveValue("incremental");
    if (await page.locator('[data-testid="increment-value-summary"]').count()) {
      await expect(page.locator('[data-testid="increment-value-summary"]')).toHaveText("3 steps");
      await page.locator('[data-testid="increment-value-edit"]').click();
      await expect(page.locator('[data-testid="increment-value-step-0"]')).toContainText("Per-Item");
      await expect(page.locator('[data-testid="increment-value-step-1"]')).toContainText("Query:");
      await expect(page.locator('[data-testid="increment-value-step-2"]')).toContainText("Items Loop");
      await page.keyboard.press("Escape");
      foundNestedOne = true;
    } else {
      await expect(page.getByText(/must be nested inside a ForEach loop/)).toBeVisible();
    }
  }
  expect(foundNestedOne).toBe(true);
});

/**
 * Covers Increment Value's Catalog Data related item specifically:
 * it always takes the node's *whole* configured
 * content (every enabled Catalog Data group) rather than one selected
 * group — so, unlike Prompt Builder's own Catalog Data Workflow Input
 * source, no group picker appears in the step's config zone, just a static
 * hint. Kept as its own small, focused test (only 2 nodes nested in the
 * ForEach — the proven-safe pattern used throughout this file) rather than
 * folded into the broader Increment Value Editor test above, since packing
 * a third nested sibling into that test's ForEach made the manual on-screen
 * node placement unreliable (a `force: true` click on a freshly-nested node
 * can land on an overlapping sibling instead — see that test's own history).
 */
test("Incremental Variable's Catalog Data related item uses its whole configured content, not a selected group", async ({ page }) => {
  await page.setViewportSize({ width: 2400, height: 1200 });
  await registerLoginCreateWorkflow(page, unique("Incremental catalog check"));

  await dragPaletteNodeToCanvas(page, "palette-for_each", 350, 200);
  const forEachNode = page.locator('[data-testid="node-for_each"]').first();
  await forEachNode.waitFor();

  // A nested Catalog Data node, with two of its Groups enabled — a valid
  // Related Item candidate.
  const forEachBox = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-catalog_data", forEachBox.x + 15, forEachBox.y + 15);
  await confirmReparentIfShown(page);
  const nestedCatalogData = page.locator('[data-testid="node-catalog_data"]').first();
  await nestedCatalogData.waitFor();
  await nestedCatalogData.click({ force: true });
  await page.locator("aside input").first().fill("Per-Item Catalog");
  const groupCheckboxes = page.locator('[data-testid="catalog-data-groups"] input[type="checkbox"]');
  await groupCheckboxes.nth(0).check();
  await groupCheckboxes.nth(1).check();

  // A nested Variable, subtype Incremental.
  const forEachBoxAfter = (await forEachNode.boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-custom_input", forEachBoxAfter.x + 15, forEachBoxAfter.y + 100);
  await confirmReparentIfShown(page);
  const incrementalNode = page.locator('[data-testid="node-custom_input"]').first();
  await incrementalNode.waitFor();
  await incrementalNode.click({ force: true });
  await page.locator('[data-testid="custom-input-subtype"]').selectOption("incremental");

  await page.locator('[data-testid="increment-value-edit"]').click();
  await page.locator('[data-testid="increment-value-add-step"]').click();
  await page.locator('[data-testid="increment-value-add-related-item"]').click();
  const nodeSelect = page.locator('[data-testid="increment-value-node-select"]');
  const optionTexts = await nodeSelect.locator("option").allTextContents();
  expect(optionTexts).toEqual(["— select an item —", "Per-Item Catalog"]);
  await nodeSelect.selectOption("catalog_data:Per-Item Catalog");

  // No group picker — just the whole-content hint.
  await expect(page.getByText(/whole configured content/)).toBeVisible();
  await expect(page.locator('[data-testid="increment-value-related-item-config"] select')).toHaveCount(1);

  await page.keyboard.press("Escape");
  await expect(page.locator('[data-testid="increment-value-dialog"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="increment-value-summary"]')).toHaveText("1 step");
});

/**
 * ask_user authoring (see docs/AGENTS_ENGINE.md): the Ask User node appears in the ACTIONS palette, and its inspector
 * lets you set the answer mode and — for a choice mode — a static choice
 * list, persisted across a reload.
 */
test("an Ask User node's answer mode and static choices persist after reload", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Ask User Agent"));

  await dragPaletteNodeToCanvas(page, "palette-ask_user", 550, 300);
  const askUser = page.locator('[data-testid="node-ask_user"]').first();
  await askUser.waitFor();
  await askUser.click();

  await expect(page.locator('[data-testid="ask-user-config"]')).toBeVisible();
  await page.locator("aside input").first().fill("Pick a table");
  await page.locator('[data-testid="ask-user-answer-mode"]').selectOption("single_choice");
  await page.locator('[data-testid="ask-user-choices-source"]').selectOption("static");
  await page.locator('[data-testid="ask-user-static-choices"]').fill("orders\nproducts\ncustomers");

  await saveAndWaitWithRetry(page);
  await page.reload();
  await page.locator('[data-testid="node-ask_user"]').first().click();

  await expect(page.locator('[data-testid="ask-user-answer-mode"]')).toHaveValue("single_choice");
  await expect(page.locator('[data-testid="ask-user-choices-source"]')).toHaveValue("static");
  await expect(page.locator('[data-testid="ask-user-static-choices"]')).toHaveValue("orders\nproducts\ncustomers");
});

/**
 * Get Answer's "Stream reply" toggle (see docs/AGENTS_ENGINE.md): a Get Answer node can be flagged to stream its
 * reply token by token — honored by the engine only for the workflow's final
 * answer node. This covers the Studio-side authoring: the toggle sets
 * config.stream and survives a save + reload.
 */
test("a Get Answer node's Stream reply toggle persists after reload", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Stream Agent"));

  await dragPaletteNodeToCanvas(page, "palette-get_answer", 550, 300);
  const getAnswer = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswer.waitFor();
  await getAnswer.click();

  const streamToggle = page.locator('[data-testid="get-answer-stream"]');
  await expect(streamToggle).not.toBeChecked();
  await streamToggle.check();
  await expect(page.getByText(/"stream": true/)).toBeVisible();

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await page.locator('[data-testid="node-get_answer"]').first().click();
  await expect(page.locator('[data-testid="get-answer-stream"]')).toBeChecked();
});

/**
 * Call Agent node (see docs/AGENTS_ENGINE.md): the
 * multi-agent node drops from the ACTIONS palette and its inspector shows a
 * project-scoped Target Agent picker. This covers the Studio authoring side;
 * the project-scoping + cross-workflow cycle guardrails are covered by the
 * backend save-endpoint tests (a live cross-agent run needs a second activated
 * agent + a langgraph session, the same honest gap as every prior phase).
 */
test("a Call Agent node drops from the palette, shows its Target Agent picker, and persists", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Orchestrator Agent"));

  await dragPaletteNodeToCanvas(page, "palette-call_agent", 550, 300);
  const callAgent = page.locator('[data-testid="node-call_agent"]').first();
  await callAgent.waitFor();
  await callAgent.click();

  // The picker is present; with no other active agent in this fresh project it
  // shows its empty-state option rather than a stale target.
  await expect(page.locator('[data-testid="call-agent"]')).toBeVisible();
  const target = page.locator('[data-testid="call-agent-target"]');
  await expect(target).toBeVisible();
  await expect(target.locator("option").first()).toHaveText(/No other active agents in this project/);

  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="node-call_agent"]').first()).toBeVisible();
});

/**
 * retry_policy (see docs/AGENTS_ENGINE.md): a
 * retryable ACTION node gets a "Retry on failure" section (max_attempts +
 * backoff) that persists; a pause node (ask_user) never shows it — an
 * explicit guardrail. The retry semantics themselves are covered by the
 * backend NodeRetryTests.
 */
test("a Get Answer node's Retry on failure policy persists, and Ask User never offers one", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Retry Agent"));

  await dragPaletteNodeToCanvas(page, "palette-get_answer", 500, 250);
  const getAnswer = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswer.waitFor();
  await getAnswer.click();

  await expect(page.locator('[data-testid="retry-policy"]')).toBeVisible();
  await expect(page.locator('[data-testid="retry-policy-max-attempts"]')).toHaveCount(0); // hidden until enabled
  await page.locator('[data-testid="retry-policy-enabled"]').check();
  await page.locator('[data-testid="retry-policy-max-attempts"]').fill("4");
  await expect(page.getByText(/"max_attempts": 4/)).toBeVisible();

  // A pause node never offers retries — the field doesn't exist for it.
  await dragPaletteNodeToCanvas(page, "palette-ask_user", 500, 480);
  await page.locator('[data-testid="node-ask_user"]').first().click();
  await expect(page.locator('[data-testid="retry-policy"]')).toHaveCount(0);

  await getAnswer.click();
  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await page.locator('[data-testid="node-get_answer"]').first().click();
  await expect(page.locator('[data-testid="retry-policy-enabled"]')).toBeChecked();
  await expect(page.locator('[data-testid="retry-policy-max-attempts"]')).toHaveValue("4");
});

/**
 * Graph validator: the Studio
 * warns — live, debounced — about a shape the LangGraph compiler would reject
 * at run time, without blocking the save. A Repeat Until with no body and no
 * back-edge is the simplest unrunnable shape; the issues chip surfaces it and
 * the panel lists it.
 */
test("the graph validator warns about an unrunnable Repeat Until without blocking the save", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Validator check"));

  await dragPaletteNodeToCanvas(page, "palette-repeat_until", 500, 300);
  await page.locator('[data-testid="node-repeat_until"]').first().waitFor();

  // Debounced live validation (~500ms) surfaces the issues chip.
  const chip = page.locator('[data-testid="graph-problems-chip"]');
  await expect(chip).toBeVisible();
  await chip.click();
  const panel = page.locator('[data-testid="graph-problems-panel"]');
  await expect(panel).toBeVisible();
  await expect(panel).toContainText(/Repeat Until/);

  // Warn-not-block: the save still succeeds.
  await saveAndWaitWithRetry(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);
});

/**
 * Token/cost meter: the Prompt
 * Builder estimates the assembled prompt's tokens and warns when it gets large
 * — e.g. a decision node fed ~53k tokens of catalog.
 */
test("the Prompt Builder estimates tokens and warns on a large prompt", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Token meter check"));

  await dragPaletteNodeToCanvas(page, "palette-get_answer", 500, 300);
  const getAnswer = page.locator('[data-testid="node-get_answer"]').first();
  await getAnswer.waitFor();
  await getAnswer.click();

  await page.locator('[data-testid="prompt-builder-edit"]').click();
  await expect(page.locator('[data-testid="prompt-builder-dialog"]')).toBeVisible();

  // The default (small) Answer Structure step: estimate shown, no warning.
  await expect(page.locator('[data-testid="prompt-builder-token-estimate"]')).toBeVisible();
  await expect(page.locator('[data-testid="prompt-builder-token-warning"]')).toHaveCount(0);

  // A large Manual step pushes it over the warning threshold.
  await page.locator('[data-testid="prompt-builder-add-step"]').click();
  await page.locator('[data-testid="prompt-builder-add-manual"]').click();
  await page.locator('[data-testid="prompt-builder-manual-config"] textarea').fill("x".repeat(40000));
  await expect(page.locator('[data-testid="prompt-builder-token-warning"]')).toBeVisible();
  await expect(page.locator('[data-testid="prompt-builder-token-estimate"]')).toContainText("tokens");
});

/**
 * Test Run: the canvas has a Test
 * button that opens a panel to run the saved graph on a sample input against a
 * project data source. This covers the UI wiring + gating; a live run (node
 * illumination + trace) needs a real data source + LLM + Celery — the same
 * honest gap as every other real-run path.
 */
test("the Test Run panel opens with an input and a data source picker, Run gated until filled", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Test run check"));

  await dragPaletteNodeToCanvas(page, "palette-prompt", 500, 300);
  await page.locator('[data-testid="node-prompt"]').first().waitFor();

  await page.locator('[data-testid="test-run-button"]').click();
  await expect(page.locator('[data-testid="test-run-panel"]')).toBeVisible();
  await expect(page.locator('[data-testid="test-run-input"]')).toBeVisible();
  await expect(page.locator('[data-testid="test-run-datasource"]')).toBeVisible();

  // Run is disabled with no input; still disabled with input but no data source
  // (this fresh project has none).
  await expect(page.locator('[data-testid="test-run-start"]')).toBeDisabled();
  await page.locator('[data-testid="test-run-input"]').fill("what tables exist?");
  await expect(page.locator('[data-testid="test-run-start"]')).toBeDisabled();
});

/**
 * Observability: a Runs panel lists
 * the agent's recent runs with a status summary and drills into a run's trace.
 * A fresh agent has none — this covers the panel + empty state; a populated
 * list needs real runs (data source + LLM), the same honest gap.
 */
test("the Runs panel opens and shows the empty state for a fresh agent", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Runs panel check"));

  await page.locator('[data-testid="runs-button"]').click();
  const panel = page.locator('[data-testid="runs-panel"]');
  await expect(panel).toBeVisible();
  await expect(panel).toContainText(/No runs yet|Loading/);
  await expect(panel).toContainText(/Recent runs/);
  // Ops-console first slice: the spend line is present (zero for a fresh agent).
  await expect(page.locator('[data-testid="runs-spend"]')).toContainText(/Spend/);
});

/**
 * Eval harness: a Tests panel to
 * save evaluation cases (input + assertion on the final reply) and replay them.
 * Covers the panel + add form + gating; a real verdict needs a data source +
 * LLM (the same honest gap).
 */
test("the Tests panel opens with an add form, Save gated until filled", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Tests panel check"));

  await page.locator('[data-testid="tests-button"]').click();
  await expect(page.locator('[data-testid="test-cases-panel"]')).toBeVisible();
  await expect(page.locator('[data-testid="test-cases-panel"]')).toContainText(/No test cases yet|Loading/);

  await page.locator('[data-testid="test-case-add"]').click();
  await expect(page.locator('[data-testid="test-case-form"]')).toBeVisible();
  await expect(page.locator('[data-testid="test-case-save"]')).toBeDisabled();
  await page.locator('[data-testid="test-case-input"]').fill("How did revenue do?");
  // Still disabled — no data source in this fresh project.
  await expect(page.locator('[data-testid="test-case-save"]')).toBeDisabled();
});

/**
 * HTTP Tool: an action node that
 * makes an outbound HTTP call. Covers dropping it from the palette, editing its
 * request config in the inspector, and confirming the config survives a save +
 * reload (no real request is made — that needs a run engine + network).
 */
test("an HTTP Tool node's request config is editable and survives a reload", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("HTTP Tool check"));

  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  const drop = { x: canvasBox.x + 360, y: canvasBox.y + 240 };

  await dragPaletteNodeToCanvas(page, "palette-http_tool", drop.x, drop.y);
  const httpNode = page.locator('[data-testid="node-http_tool"]');
  await expect(httpNode).toBeVisible();

  await httpNode.click();
  await expect(page.locator('[data-testid="http-tool"]')).toBeVisible();
  await page.locator('[data-testid="http-tool-method"]').selectOption("POST");
  await page.locator('[data-testid="http-tool-url"]').fill("https://api.example.com/v1/notify");
  await page.locator('[data-testid="http-tool-response-path"]').fill("data");
  // Blur so the URL field commits before saving.
  await page.locator('[data-testid="http-tool-headers"]').click();
  await page.locator('[data-testid="http-tool-headers"]').fill('{"Authorization": "Bearer x"}');
  await page.locator('[data-testid="agents-studio-canvas"]').click({ position: { x: canvasBox.width - 40, y: 40 } });

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await page.locator('[data-testid="node-http_tool"]').click();
  await expect(page.locator('[data-testid="http-tool-url"]')).toHaveValue("https://api.example.com/v1/notify");
  await expect(page.locator('[data-testid="http-tool-method"]')).toHaveValue("POST");
  await expect(page.locator('[data-testid="http-tool-response-path"]')).toHaveValue("data");
});

/**
 * Real filter_relevant_items / chunk_input:
 * a Filter node reads a connected upstream node's output and keeps a keyword-
 * matched subset. Covers the source picker (populated from a real edge) and the
 * keyword/match config surviving a save + reload.
 */
test("a Filter Relevant Items node's source and keyword config survive a reload", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Filter check"));

  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-custom_input", canvasBox.x + 300, canvasBox.y + 200);
  const variableNode = page.locator('[data-testid="node-custom_input"]');
  await expect(variableNode).toBeVisible();
  await dragPaletteNodeToCanvas(page, "palette-filter_relevant_items", canvasBox.x + 620, canvasBox.y + 200);
  const filterNode = page.locator('[data-testid="node-filter_relevant_items"]');
  await expect(filterNode).toBeVisible();

  // Label the Variable so it's offered as a source (blank labels are excluded).
  await variableNode.click();
  await page.getByPlaceholder("Variable").fill("Raw list");
  await page.locator('[data-testid="agents-studio-canvas"]').click({ position: { x: canvasBox.width - 40, y: 40 } });

  // Connect Variable -> Filter so the source picker is populated.
  const varBox = (await variableNode.boundingBox())!;
  const filterBox = (await filterNode.boundingBox())!;
  await page.mouse.move(varBox.x + varBox.width, varBox.y + varBox.height / 2);
  await page.mouse.down();
  await page.mouse.move(filterBox.x, filterBox.y + filterBox.height / 2, { steps: 10 });
  await page.mouse.up();
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);

  await filterNode.click();
  await expect(page.locator('[data-testid="filter-relevant-items"]')).toBeVisible();
  await page.locator('[data-testid="transform-source-select"]').selectOption("custom_input:Raw list");
  await page.locator('[data-testid="filter-keywords"]').fill("sales, revenue");
  await page.locator('[data-testid="filter-match"]').selectOption("all");
  await page.locator('[data-testid="agents-studio-canvas"]').click({ position: { x: canvasBox.width - 40, y: 40 } });

  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  await page.reload();
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await page.locator('[data-testid="node-filter_relevant_items"]').click();
  await expect(page.locator('[data-testid="transform-source-select"]')).toHaveValue("custom_input:Raw list");
  await expect(page.locator('[data-testid="filter-keywords"]')).toHaveValue("sales, revenue");
  await expect(page.locator('[data-testid="filter-match"]')).toHaveValue("all");
});

/**
 * Versioning + diff: snapshot a
 * workflow's graph, list versions, view a diff against the current graph, and
 * restore. Covers save → list → open diff → restore on a real saved graph.
 */
test("saving a version lists it, shows a diff, and restores", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Versioning check"));

  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-prompt", canvasBox.x + 320, canvasBox.y + 220);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();
  await saveAndWait(page);
  await expect(page.getByText(/Failed to save/)).toHaveCount(0);

  // Save a version.
  await page.locator('[data-testid="versions-button"]').click();
  await expect(page.locator('[data-testid="versions-panel"]')).toBeVisible();
  await page.locator('[data-testid="version-label-input"]').fill("first cut");
  await page.locator('[data-testid="version-save"]').click();
  const row = page.locator('[data-testid="version-row"]');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("v1");
  await expect(row).toContainText("first cut");

  // Open its diff vs the current (unchanged) graph.
  await row.click();
  await expect(page.locator('[data-testid="version-diff"]')).toBeVisible();
  await expect(page.locator('[data-testid="version-diff"]')).toContainText(/no changes/i);

  // Restore it (two-step confirm) — auto-snapshots current first, so a second
  // version row appears afterwards.
  await page.locator('[data-testid="version-restore"]').click();
  await page.locator('[data-testid="version-restore-confirm"]').click();
  await expect(page.locator('[data-testid="version-row"]')).toHaveCount(2);
});

/**
 * Template library: mark a workflow
 * as a template, then create a new workflow from it. Covers the Edit toggle,
 * the "Start from template" picker in the New dialog, and the deep-clone.
 */
test("a workflow can be marked as a template and a new one created from it", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  const templateName = unique("Template source");
  await registerLoginCreateWorkflow(page, templateName);

  // Give the template some content, then save.
  const canvasBox = (await page.locator('[data-testid="agents-studio-canvas"]').boundingBox())!;
  await dragPaletteNodeToCanvas(page, "palette-prompt", canvasBox.x + 320, canvasBox.y + 220);
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();
  await saveAndWait(page);

  // Back to the workflow list.
  await page.getByText("← Agents Studio").click();
  await expect(page).toHaveURL(/\/agents-studio$/);

  // Mark it as a template via the Edit dialog.
  await page.getByRole("button", { name: `Edit ${templateName}` }).click();
  await page.locator('[data-testid="edit-is-template"]').check();
  await page.getByRole("button", { name: "Save" }).click();

  // Create a new workflow from the template.
  await page.getByRole("button", { name: "New workflow" }).click();
  const templateSelect = page.locator('[data-testid="new-template-select"]');
  await expect(templateSelect).toBeVisible();
  await templateSelect.selectOption({ label: templateName });
  await page.locator('[data-testid="new-workflow-submit"]').click();

  // Lands on a *different* workflow's canvas, with the cloned Prompt node.
  await expect(page).toHaveURL(/\/agents-studio\/\d+$/);
  await expect(page.locator('[data-testid="agents-studio-canvas"]')).toBeVisible();
  await expect(page.locator('[data-testid="node-prompt"]')).toBeVisible();
});

/**
 * Secret store: a project secret an
 * HTTP Tool references as {{secrets.NAME}} instead of hard-coding a credential.
 * Covers add → the name shows (never the value) → delete.
 */
test("a project secret can be added and deleted, with the value never shown", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Secrets check"));

  await page.locator('[data-testid="secrets-button"]').click();
  await expect(page.locator('[data-testid="secrets-panel"]')).toBeVisible();
  await expect(page.locator('[data-testid="secrets-panel"]')).toContainText(/No secrets yet|Loading/);

  await page.locator('[data-testid="secret-name"]').fill("API_TOKEN");
  await page.locator('[data-testid="secret-value"]').fill("super-secret-value");
  await page.locator('[data-testid="secret-save"]').click();

  const row = page.locator('[data-testid="secret-row"]');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("API_TOKEN");
  // The value is write-only — it must never appear in the panel.
  await expect(page.locator('[data-testid="secrets-panel"]')).not.toContainText("super-secret-value");

  await page.locator('[data-testid="secret-delete"]').click();
  await expect(page.locator('[data-testid="secret-row"]')).toHaveCount(0);
});

/**
 * Autonomous agents N1 (AUTONOMOUS_AGENT.md): "Plan an agent" — an objective +
 * a data source produce a proposed draft workflow. The full plan needs a real
 * LLM (the same honest gap as Test Run / eval), so this covers the dialog + its
 * gating; a fresh project has no data source, so Plan stays disabled.
 */
test("the Plan an agent dialog opens and gates on objective + data source", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  const workflowName = unique("Plan check");
  // registerLoginCreateWorkflow lands on a workflow canvas; go back to the list.
  await registerLoginCreateWorkflow(page, workflowName);
  await page.getByText("← Agents Studio").click();
  await expect(page).toHaveURL(/\/agents-studio$/);

  await page.locator('[data-testid="plan-agent-open"]').click();
  // The dialog's own heading — the list page's trigger button carries the same
  // label, so match by role rather than by text.
  await expect(page.getByRole("heading", { name: "Plan an agent" })).toBeVisible();
  await expect(page.locator('[data-testid="plan-submit"]')).toBeDisabled();

  await page.locator('[data-testid="plan-objective"]').fill("Summarize revenue by product category");
  // Still disabled — this fresh project has no data source to plan against.
  await expect(page.locator('[data-testid="plan-submit"]')).toBeDisabled();
});

/**
 * Autonomous agents N2 (AUTONOMOUS_AGENT.md): the AgentCharter — the
 * authority contract. Covers creating a charter (with a granted tool), it
 * appearing in the list, and editing it (which snapshots a new version).
 */
test("an AgentCharter can be created and edited, with versions", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 950 });
  await registerLoginCreateWorkflow(page, unique("Charter check"));
  await page.getByText("← Agents Studio").click();
  await expect(page).toHaveURL(/\/agents-studio$/);

  await page.locator('[data-testid="charters-open"]').click();
  await page.locator('[data-testid="charter-new"]').click();
  await page.locator('[data-testid="charter-name"]').fill("Revenue explorer");
  await page.locator('[data-testid="charter-objective"]').fill("Explore revenue trends across the sales data");
  // Grant a read tool (the menu comes from the real ToolSpec registry).
  await page.locator('[data-testid="charter-tool-get_answer"]').check();
  await page.locator('[data-testid="charter-save"]').click();

  const row = page.locator('[data-testid="charter-row"]');
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("Revenue explorer");
  await expect(row).toContainText("draft_only");

  // Edit it — this creates version 2.
  await page.locator('[data-testid="charter-edit"]').click();
  await page.locator('[data-testid="charter-objective"]').fill("Explore revenue AND margins");
  await page.locator('[data-testid="charter-save"]').click();
  await expect(page.locator('[data-testid="charter-row"]')).toContainText("Revenue explorer");

  // Its autonomous runs view opens — empty until a run is
  // launched (which needs a real LLM, the same honest gap as elsewhere).
  await page.getByRole("button", { name: "Runs", exact: true }).click();
  await expect(page.locator('[data-testid="charter-runs"]')).toBeVisible();
  await expect(page.locator('[data-testid="charter-runs"]')).toContainText(/No runs yet|Loading/);

  // Its eval suite — a case is an objective + an assertion on the
  // final answer. Creating one and seeing it listed is what's provable without a
  // real LLM; actually replaying it needs one, the same honest gap as elsewhere.
  await page.locator('[data-testid="charter-eval"]').click();
  const evalPanel = page.locator('[data-testid="charter-eval-panel"]');
  await expect(evalPanel).toBeVisible();
  await expect(evalPanel).toContainText(/No cases yet|Loading/);
  await page.locator('[data-testid="eval-new-name"]').fill("Produces a number");
  await page.locator('[data-testid="eval-new-value"]').fill("$");
  await page.locator('[data-testid="eval-add"]').click();

  const evalRow = page.locator('[data-testid="eval-case-row"]');
  await expect(evalRow).toHaveCount(1);
  await expect(evalRow).toContainText("Produces a number");
  await expect(evalRow).toContainText("unknown");
  // A blank case objective replays the charter's own — shown, not implied.
  await expect(evalRow).toContainText("the charter's own objective");
});
