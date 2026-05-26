import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppHeader } from "./app-header";

const mockPathname = vi.fn();
const mockUseOrganization = vi.fn();
const mockUseProject = vi.fn();
const mockUseCurrentUser = vi.fn();

vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname(),
}));

vi.mock("@/hooks/useOrganizations", () => ({
  useOrganization: (...args: unknown[]) => mockUseOrganization(...args),
}));

vi.mock("@/hooks/useProjects", () => ({
  useProject: (...args: unknown[]) => mockUseProject(...args),
}));

vi.mock("@/hooks/useAccounts", () => ({
  useCurrentUser: () => mockUseCurrentUser(),
}));

vi.mock("@/components/logout-button", () => ({
  LogoutButton: () => <button type="button">Sign out</button>,
}));

describe("AppHeader", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseOrganization.mockReturnValue({ data: undefined });
    mockUseProject.mockReturnValue({ data: undefined });
    mockUseCurrentUser.mockReturnValue({ data: { is_superuser: false } });
  });

  it("shows the SourceIQ wordmark beside the logo on the organizations list", () => {
    mockPathname.mockReturnValue("/orgs");
    render(<AppHeader />);

    // Logo and wordmark are one branding link, the same pairing ProjectSidebar
    // uses — not two separate links to the same destination.
    const brand = screen.getByRole("link", { name: /SourceIQ/ });
    expect(brand).toHaveAttribute("href", "/orgs");
    expect(within(brand).getByText("SourceIQ")).toBeInTheDocument();
    expect(within(brand).getByRole("img", { name: "SourceIQ" })).toBeInTheDocument();
  });

  it("shows it on an organization's project list too, alongside the breadcrumb", () => {
    mockPathname.mockReturnValue("/orgs/acme/projects");
    mockUseOrganization.mockReturnValue({ data: { slug: "acme", name: "Acme" } });
    render(<AppHeader />);

    expect(screen.getByRole("link", { name: /SourceIQ/ })).toBeInTheDocument();
    // The wordmark is branding, not a breadcrumb crumb — the trail is intact.
    expect(screen.getByRole("link", { name: "Organizations" })).toHaveAttribute("href", "/orgs");
    expect(screen.getByRole("link", { name: "Acme" })).toHaveAttribute("href", "/orgs/acme/projects");
  });
});
