import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { PermissionGrid } from "@/types/authz";
import { ProjectSidebar } from "./project-sidebar";

vi.mock("next/navigation", () => ({
  usePathname: () => "/orgs/acme/projects/1",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

const ALL_MODULES: PermissionGrid = {
  dashboard: ["view"],
  datasources: ["view"],
  catalog: ["view"],
  kpis: ["view"],
  sqldev: ["view"],
  documentation: ["view"],
  agents_studio: ["view"],
  agents_workspace: ["view"],
  project_settings: ["view"],
};

function renderSidebar(permissions: PermissionGrid) {
  return render(
    <ProjectSidebar
      base="/orgs/acme/projects/1"
      orgSlug="acme"
      orgName="Acme"
      projectName="Sales Sources"
      permissions={permissions}
    />
  );
}

describe("ProjectSidebar", () => {
  it("shows every module when the grid allows it, in SourceIQ order", () => {
    renderSidebar(ALL_MODULES);
    const labels = within(screen.getByRole("navigation"))
      .getAllByRole("link")
      .map((link) => link.getAttribute("aria-label")).filter(Boolean);
    expect(labels).toEqual([
      "Overview",
      "Data Sources",
      "Discovery",
      "Schema Explorer",
      "Data Profiling",
      "Quality & Integrity",
      "Relationships",
      "Data Lineage",
      "Knowledge Graph",
      "SQL Intelligence",
      "Business Rules & KPIs",
      "Documentation",
      "*Agents Studio",
      "Agents Workspace",
    ]);
  });

  it("points each entry at its route, keeping the existing URLs", () => {
    renderSidebar(ALL_MODULES);
    const href = (name: string) => screen.getByRole("link", { name }).getAttribute("href");
    expect(href("Overview")).toBe("/orgs/acme/projects/1");
    expect(href("Data Sources")).toBe("/orgs/acme/projects/1/datasources");
    expect(href("Schema Explorer")).toBe("/orgs/acme/projects/1/catalog");
    expect(href("Quality & Integrity")).toBe("/orgs/acme/projects/1/quality");
    expect(href("Relationships")).toBe("/orgs/acme/projects/1/relationships");
    expect(href("Data Lineage")).toBe("/orgs/acme/projects/1/lineage");
    expect(href("Discovery")).toBe("/orgs/acme/projects/1/discovery");
    expect(href("Data Profiling")).toBe("/orgs/acme/projects/1/profiling");
    expect(href("Knowledge Graph")).toBe("/orgs/acme/projects/1/graph");
    expect(href("SQL Intelligence")).toBe("/orgs/acme/projects/1/sqldev");
    expect(href("Business Rules & KPIs")).toBe("/orgs/acme/projects/1/kpis");
    expect(href("Documentation")).toBe("/orgs/acme/projects/1/documentation");
  });

  it("groups the entries under Explore, Analyze and AI Insights", () => {
    renderSidebar(ALL_MODULES);
    expect(screen.getByText("Explore")).toBeInTheDocument();
    expect(screen.getByText("Analyze")).toBeInTheDocument();
    expect(screen.getByText("AI Insights")).toBeInTheDocument();
  });

  it("puts Discovery and Data Profiling around Schema Explorer, Knowledge Graph after Data Lineage", () => {
    renderSidebar(ALL_MODULES);
    const explore = screen.getByText("Explore").parentElement as HTMLElement;
    const labels = within(explore)
      .getAllByRole("link")
      .map((link) => link.getAttribute("aria-label"));
    expect(labels).toEqual([
      "Data Sources",
      "Discovery",
      "Schema Explorer",
      "Data Profiling",
      "Quality & Integrity",
      "Relationships",
      "Data Lineage",
      "Knowledge Graph",
    ]);
  });

  it("hides a module the caller cannot view rather than disabling it", () => {
    const { datasources: _datasources, sqldev: _sqldev, ...rest } = ALL_MODULES;
    renderSidebar(rest);
    expect(screen.queryByRole("link", { name: "Data Sources" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "SQL Intelligence" })).not.toBeInTheDocument();
    // ...and the rest is untouched.
    expect(screen.getByRole("link", { name: "Business Rules & KPIs" })).toBeInTheDocument();
  });

  it("hides every catalog-backed screen without catalog: view", () => {
    const { catalog: _catalog, ...rest } = ALL_MODULES;
    renderSidebar(rest);
    for (const name of [
      "Discovery",
      "Schema Explorer",
      "Data Profiling",
      "Quality & Integrity",
      "Relationships",
      "Data Lineage",
      "Knowledge Graph",
    ]) {
      expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
    }
    expect(screen.getByRole("link", { name: "Data Sources" })).toBeInTheDocument();
  });

  it("drops a whole section when none of its modules survive", () => {
    const { agents_studio: _studio, agents_workspace: _workspace, ...rest } = ALL_MODULES;
    renderSidebar(rest);
    expect(screen.queryByText("AI Insights")).not.toBeInTheDocument();
  });

  it("hides the settings cog without project_settings", () => {
    const { project_settings: _settings, ...rest } = ALL_MODULES;
    renderSidebar(rest);
    expect(screen.queryByLabelText("Project settings")).not.toBeInTheDocument();
  });

  it("shows the SourceIQ wordmark", () => {
    renderSidebar(ALL_MODULES);
    expect(screen.getByText("SourceIQ")).toBeInTheDocument();
  });

  it("shows nothing but the shell for an empty grid", () => {
    renderSidebar({});
    expect(screen.queryByRole("link", { name: "Overview" })).not.toBeInTheDocument();
    expect(screen.queryByText("Explore")).not.toBeInTheDocument();
  });
});
