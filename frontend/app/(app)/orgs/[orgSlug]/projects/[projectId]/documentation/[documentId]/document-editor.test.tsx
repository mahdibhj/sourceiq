import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DocumentEditor } from "./document-editor";

const mockUseDocument = vi.fn();

vi.mock("@/hooks/useDocumentation", () => ({
  useDocument: (...args: unknown[]) => mockUseDocument(...args),
  useDocumentPreview: () => ({ data: "<html><body></body></html>", isFetching: false }),
  useDocumentationCoverage: () => ({ data: undefined }),
  useBuildDocument: () => ({ mutate: vi.fn(), isPending: false }),
  useReorderSections: () => ({ mutate: vi.fn() }),
  useUpdateSection: () => ({ mutate: vi.fn() }),
  useUpdateDocument: () => ({ mutate: vi.fn() }),
  useCreateSection: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useDeleteSection: () => ({ mutate: vi.fn() }),
  useScopeDatasources: () => ({ data: [] }),
  useScopeDomains: () => ({ data: [] }),
}));

vi.mock("./export-panel", () => ({ ExportPanel: () => <div>export</div> }));

function section(overrides: Record<string, unknown> = {}) {
  return {
    id: 12,
    document: 1,
    block_type: "catalog_summary",
    title: "Catalog summary",
    body_markdown: "",
    is_included: true,
    ordinal_position: 0,
    config: {},
    ...overrides,
  };
}

function documentWith(sections: ReturnType<typeof section>[]) {
  return {
    id: 1,
    title: "Delivery doc",
    status: "draft",
    language: "en",
    current_version: null,
    sections,
  };
}

/**
 * The preview is a blob-URL iframe, which jsdom will not actually load — so
 * these stand in a real element for the anchor the editor looks up, and assert
 * on the scroll call rather than on pixels.
 */
function stubPreviewDocument(anchors: string[]) {
  const scrolled: string[] = [];
  const iframe = document.querySelector("iframe") as HTMLIFrameElement;
  const framed = document.implementation.createHTMLDocument("preview");
  for (const anchor of anchors) {
    const el = framed.createElement("div");
    el.id = anchor;
    el.scrollIntoView = () => scrolled.push(anchor);
    framed.body.appendChild(el);
  }
  Object.defineProperty(iframe, "contentDocument", { value: framed, configurable: true });
  return { iframe, scrolled };
}

describe("DocumentEditor — outline click scrolls the preview", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // jsdom implements neither half of the blob-URL API the preview uses.
    URL.createObjectURL = vi.fn(() => "blob:preview");
    URL.revokeObjectURL = vi.fn();
    mockUseDocument.mockReturnValue({ data: documentWith([section()]), isLoading: false, error: null });
  });

  it("scrolls the preview to the section's anchor", () => {
    render(<DocumentEditor documentId={1} projectId={1} base="/orgs/acme/projects/1" />);
    const { scrolled } = stubPreviewDocument(["section-12"]);

    fireEvent.click(screen.getByText("Catalog summary"));

    expect(scrolled).toEqual(["section-12"]);
  });

  it("re-scrolls when the same row is clicked again", () => {
    render(<DocumentEditor documentId={1} projectId={1} base="/orgs/acme/projects/1" />);
    const { scrolled } = stubPreviewDocument(["section-12"]);

    // Held onto rather than re-queried: once selected, the inspector shows the
    // same title, so the text is no longer unique on the page.
    const row = screen.getByText("Catalog summary");
    fireEvent.click(row);
    fireEvent.click(row);

    // After scrolling further down by hand, clicking the row again is the
    // natural way back — so a repeat click must not be a no-op.
    expect(scrolled).toEqual(["section-12", "section-12"]);
  });

  it("selects an excluded section without scrolling — it isn't in the document", () => {
    mockUseDocument.mockReturnValue({
      data: documentWith([section({ id: 9, title: "Dropped", is_included: false })]),
      isLoading: false,
      error: null,
    });
    render(<DocumentEditor documentId={1} projectId={1} base="/orgs/acme/projects/1" />);
    const { scrolled } = stubPreviewDocument(["section-9"]);

    fireEvent.click(screen.getByText("Dropped"));

    expect(scrolled).toEqual([]);
    // Still selected, so the inspector opens and it can be re-included there.
    expect(screen.getByRole("button", { name: "Delete section" })).toBeInTheDocument();
  });

  it("re-applies the scroll when the preview reloads after an edit", () => {
    render(<DocumentEditor documentId={1} projectId={1} base="/orgs/acme/projects/1" />);
    const { iframe, scrolled } = stubPreviewDocument(["section-12"]);

    fireEvent.click(screen.getByText("Catalog summary"));
    // A regenerated preview is a fresh document; without the onLoad pass every
    // edit would throw the reader back to page one.
    fireEvent.load(iframe);

    expect(scrolled).toEqual(["section-12", "section-12"]);
  });
});
