import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ContextRail } from "./context-rail";

vi.mock("./relevant-tables-panel", () => ({ RelevantTablesPanel: () => <div>tables body</div> }));
vi.mock("./related-knowledge-panel", () => ({ RelatedKnowledgePanel: () => <div>knowledge body</div> }));
vi.mock("./source-tables-read-panel", () => ({ SourceTablesReadPanel: () => <div>sources body</div> }));

const splitter = () => screen.queryByRole("separator", { name: /Resize relevant tables/ });
const tablesHeader = () => screen.getByRole("button", { name: /Relevant tables/ });
const knowledgeHeader = () => screen.getByRole("button", { name: /Related knowledge/ });

describe("ContextRail", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("shows both halves and a splitter between them by default", () => {
    render(<ContextRail queryExecId={1} projectId={1} />);

    expect(screen.getByText("tables body")).toBeInTheDocument();
    expect(screen.getByText("knowledge body")).toBeInTheDocument();
    expect(splitter()).toBeInTheDocument();
  });

  it("collapses a half to its header, leaving the header clickable to reopen", () => {
    render(<ContextRail queryExecId={1} projectId={1} />);

    fireEvent.click(tablesHeader());
    expect(screen.queryByText("tables body")).not.toBeInTheDocument();
    expect(tablesHeader()).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("knowledge body")).toBeInTheDocument();

    fireEvent.click(tablesHeader());
    expect(screen.getByText("tables body")).toBeInTheDocument();
  });

  it("drops the splitter when only one half is open — there is nothing to trade", () => {
    render(<ContextRail queryExecId={1} projectId={1} />);

    fireEvent.click(knowledgeHeader());
    expect(splitter()).not.toBeInTheDocument();

    fireEvent.click(knowledgeHeader());
    expect(splitter()).toBeInTheDocument();
  });

  it("can collapse both at once, leaving just the two headers", () => {
    render(<ContextRail queryExecId={1} projectId={1} />);

    fireEvent.click(tablesHeader());
    fireEvent.click(knowledgeHeader());

    expect(screen.queryByText("tables body")).not.toBeInTheDocument();
    expect(screen.queryByText("knowledge body")).not.toBeInTheDocument();
    expect(tablesHeader()).toBeInTheDocument();
    expect(knowledgeHeader()).toBeInTheDocument();
  });

  it("remembers which halves were collapsed across a remount", () => {
    const { unmount } = render(<ContextRail queryExecId={1} projectId={1} />);
    fireEvent.click(knowledgeHeader());
    unmount();

    render(<ContextRail queryExecId={1} projectId={1} />);
    expect(screen.queryByText("knowledge body")).not.toBeInTheDocument();
    expect(screen.getByText("tables body")).toBeInTheDocument();
  });

  it("restores a saved split, and ignores one outside the clamp", () => {
    localStorage.setItem("sqldev-context-rail-split", "0.7");
    const { unmount } = render(<ContextRail queryExecId={1} projectId={1} />);
    expect(screen.getByText("tables body").closest("[style]")).toHaveStyle({ height: "70%" });
    unmount();

    // A corrupt or out-of-range value falls back rather than collapsing the
    // rail to a sliver that can't be dragged back.
    localStorage.setItem("sqldev-context-rail-split", "0.99");
    render(<ContextRail queryExecId={1} projectId={1} />);
    expect(screen.getByText("tables body").closest("[style]")).toHaveStyle({ height: "50%" });
  });

  it("shows the source tables read below the split, collapsible on its own", () => {
    render(<ContextRail queryExecId={1} projectId={1} />);
    expect(screen.getByText("sources body")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Source tables read/ }));
    expect(screen.queryByText("sources body")).not.toBeInTheDocument();
    // The split above is untouched.
    expect(splitter()).toBeInTheDocument();
  });
});
