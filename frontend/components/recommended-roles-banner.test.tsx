import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { RecommendedPlan } from "@/types/authz";

const mockPlan = vi.fn();
const mockRefetch = vi.fn();
vi.mock("@/hooks/usePermissions", () => ({
  useRecommendedPlan: () => mockPlan(),
}));

const mockApply = vi.fn();
vi.mock("@/lib/actions/authz", () => ({
  applyRecommendedPlan: (...args: unknown[]) => mockApply(...args),
}));

import { RecommendedRolesBanner } from "./recommended-roles-banner";

const PLAN: RecommendedPlan = {
  up_to_date: false,
  changes: [
    {
      scope: "project",
      code: "architect",
      name: "Architect",
      assignment_count: 3,
      grid_diff: {
        agents_studio: { before: ["edit", "manage", "run", "view"], after: ["view"] },
      },
      project_access: null,
      grid_after: {},
    },
    {
      scope: "organization",
      code: "member",
      name: "Member (inherited read)",
      assignment_count: 5,
      grid_diff: {},
      project_access: { before: "view", after: "none" },
      grid_after: {},
    },
  ],
};

function renderBanner(plan: RecommendedPlan | undefined, canManage = true) {
  mockPlan.mockReturnValue({ data: plan, refetch: mockRefetch });
  return render(<RecommendedRolesBanner orgSlug="acme" canManage={canManage} onApplied={vi.fn()} />);
}

describe("RecommendedRolesBanner", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApply.mockResolvedValue({ ok: true, data: {} });
  });

  it("stays out of the way when nothing would change", () => {
    const { container } = renderBanner({ up_to_date: true, changes: [] });
    expect(container).toBeEmptyDOMElement();
  });

  it("renders nothing for someone who could not apply it anyway", () => {
    const { container } = renderBanner(PLAN, false);
    expect(container).toBeEmptyDOMElement();
  });

  it("announces how many assignments are at stake", () => {
    renderBanner(PLAN);
    expect(screen.getByText(/2 roles differ/)).toBeInTheDocument();
    expect(screen.getByText(/8 assignments/)).toBeInTheDocument();
  });

  it("shows the diff before anything is written", () => {
    renderBanner(PLAN);
    fireEvent.click(screen.getByRole("button", { name: "Review changes" }));
    expect(screen.getByText("agents_studio")).toBeInTheDocument();
    expect(screen.getByText("edit, manage, run, view")).toBeInTheDocument();
    expect(screen.getAllByText("view").length).toBeGreaterThan(0);
    // The organization-level change is about project access, not a grid cell.
    expect(screen.getByText(/Access to projects/)).toBeInTheDocument();
    expect(mockApply).not.toHaveBeenCalled();
  });

  it("only applies on an explicit click, and says what it will affect", async () => {
    renderBanner(PLAN);
    fireEvent.click(screen.getByRole("button", { name: "Review changes" }));
    const apply = screen.getByRole("button", { name: "Apply to 8 assignment(s)" });
    fireEvent.click(apply);
    await waitFor(() => expect(mockApply).toHaveBeenCalledWith("acme"));
  });
});
