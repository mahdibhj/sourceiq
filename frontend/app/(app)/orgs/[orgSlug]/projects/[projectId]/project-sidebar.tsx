"use client";

import Image from "next/image";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { cn } from "@/lib/utils/cn";
import { useAppChromeStore } from "@/stores/app-chrome";
import { type PermissionGrid, type ProjectModule, can } from "@/types/authz";

// Same collapse convention as components/ui/drawer.tsx and the SQL Dev
// left-panel resize — one remembered boolean, read in an effect (not the
// useState initializer) since this is a "use client" component that still
// gets server-rendered on first paint, and localStorage doesn't exist there.
const COLLAPSED_STORAGE_KEY = "project-sidebar-collapsed";

type NavItem = { href: string; label: string; icon: React.ReactNode; module: ProjectModule; beta?: boolean };

// Panel bar stays at the same x in both states so only the chevron flips; the
// chevron keeps a 1.5-unit gap from the bar either way (they used to overlap
// in the collapsed state, which read as a single smudged glyph).
function CollapseIcon({ collapsed }: { collapsed: boolean }) {
  return (
    <svg width="18" height="18" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d={collapsed ? "M6 3.5v9M7.5 6l2 2-2 2" : "M6 3.5v9M9.5 6l-2 2 2 2"}
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function BackIcon() {
  return (
    <svg width="10" height="10" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M10 3 6 8l4 5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function SettingsIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <circle cx="8" cy="8" r="2" stroke="currentColor" strokeWidth="1.3" />
      <path
        d="M8 1.5v1.6M8 12.9v1.6M14.5 8h-1.6M3.1 8H1.5M12.5 3.5l-1.1 1.1M4.6 11.3l-1.1 1.1M12.5 12.5l-1.1-1.1M4.6 4.7 3.5 3.5"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinecap="round"
      />
    </svg>
  );
}

function SignOutIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M6 2H3.5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1H6M10.5 11 14 8l-3.5-3M14 8H6"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function DashboardIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="2" y="2" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.3" />
      <rect x="9" y="2" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.3" />
      <rect x="2" y="9" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.3" />
      <rect x="9" y="9" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.3" />
    </svg>
  );
}

function DatasourcesIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <ellipse cx="8" cy="3.4" rx="5" ry="1.8" stroke="currentColor" strokeWidth="1.3" />
      <path d="M3 3.4v9.2c0 1 2.2 1.8 5 1.8s5-.8 5-1.8V3.4" stroke="currentColor" strokeWidth="1.3" />
      <path d="M3 8c0 1 2.2 1.8 5 1.8s5-.8 5-1.8" stroke="currentColor" strokeWidth="1.3" />
    </svg>
  );
}

function CatalogIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M8 2 14 5 8 8 2 5Z" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
      <path d="M2 8.2 8 11l6-2.8" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M2 11.2 8 14l6-2.8" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function QualityIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M8 1.8 13.2 4v3.7c0 3-2.2 5.4-5.2 6.5-3-1.1-5.2-3.5-5.2-6.5V4L8 1.8Z"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinejoin="round"
      />
      <path d="m5.8 8 1.5 1.5 3-3" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function RelationshipsIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="1.5" y="2" width="5" height="4" rx="1" stroke="currentColor" strokeWidth="1.3" />
      <rect x="9.5" y="10" width="5" height="4" rx="1" stroke="currentColor" strokeWidth="1.3" />
      <path d="M4 6v3a1 1 0 0 0 1 1h4.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
    </svg>
  );
}

function LineageIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <circle cx="3.5" cy="4" r="1.8" stroke="currentColor" strokeWidth="1.3" />
      <circle cx="3.5" cy="12" r="1.8" stroke="currentColor" strokeWidth="1.3" />
      <circle cx="12.5" cy="8" r="1.8" stroke="currentColor" strokeWidth="1.3" />
      <path d="M5.3 4.4 10.7 7.4M5.3 11.6l5.4-3" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
    </svg>
  );
}

function DiscoveryIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.3" />
      <path d="m10.4 10.4 3.6 3.6" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
      <path d="M7 5v4M5 7h4" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
    </svg>
  );
}

function ProfilingIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M2 13.5h12" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
      <path
        d="M2.5 11 5 7.5l2.5 2 3-5 3 3"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function GraphIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <circle cx="8" cy="3.2" r="1.7" stroke="currentColor" strokeWidth="1.3" />
      <circle cx="3.2" cy="12" r="1.7" stroke="currentColor" strokeWidth="1.3" />
      <circle cx="12.8" cy="12" r="1.7" stroke="currentColor" strokeWidth="1.3" />
      <path d="M7.2 4.7 4 10.5M8.8 4.7l3.2 5.8M4.9 12h6.2" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
    </svg>
  );
}

function KpisIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M3 13V9M8 13V4M13 13V6.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

function AgentsStudioIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="1.5" y="2" width="4.5" height="3.5" rx="1" stroke="currentColor" strokeWidth="1.3" />
      <rect x="10" y="2" width="4.5" height="3.5" rx="1" stroke="currentColor" strokeWidth="1.3" />
      <rect x="5.75" y="10.5" width="4.5" height="3.5" rx="1" stroke="currentColor" strokeWidth="1.3" />
      <path
        d="M3.75 5.5v2.3a1 1 0 0 0 1 1h1.6M12.25 5.5v2.3a1 1 0 0 1-1 1H8"
        stroke="currentColor"
        strokeWidth="1.2"
        strokeLinecap="round"
      />
      <path d="M8 8.8v1.7" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
    </svg>
  );
}

function AgentsWorkspaceIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M2 3.5A1.5 1.5 0 0 1 3.5 2h9A1.5 1.5 0 0 1 14 3.5v6A1.5 1.5 0 0 1 12.5 11H7l-3 2.5V11H3.5A1.5 1.5 0 0 1 2 9.5v-6Z"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinejoin="round"
      />
      <path d="M5.5 5.5h5M5.5 8h3" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
    </svg>
  );
}

function SqlDevIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M5.5 4 2 8l3.5 4M10.5 4 14 8l-3.5 4"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function DocumentationIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M4 1.5h5L12.5 5v8.5a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1v-11a1 1 0 0 1 1-1Z"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinejoin="round"
      />
      <path d="M8.8 1.7V5h3.4" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
      <path d="M5.7 8h4.6M5.7 10.5h4.6" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
    </svg>
  );
}

export function ProjectSidebar({
  base,
  orgSlug,
  orgName,
  projectName,
  permissions,
}: {
  base: string;
  orgSlug: string;
  orgName: string;
  projectName: string;
  /** Resolved server-side and carried on the project payload — the sidebar
      decides nothing, it reads a decision (ROLES_AND_PERMISSIONS.md). */
  permissions: PermissionGrid;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const [collapsed, setCollapsed] = useState(false);
  // Full-viewport screens (SQL Studio, SQL_DEV.md §15) take the sidebar out of
  // the DOM rather than just covering it — a covered sidebar still holds
  // tab-focusable links and is still read out by screen readers.
  const sidebarHidden = useAppChromeStore((s) => s.sidebarHidden);

  useEffect(() => {
    setCollapsed(localStorage.getItem(COLLAPSED_STORAGE_KEY) === "true");
  }, []);

  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      const next = !prev;
      localStorage.setItem(COLLAPSED_STORAGE_KEY, String(next));
      return next;
    });
  };

  const handleSignOut = async () => {
    await fetch("/api/auth/logout", { method: "POST" });
    router.push("/login");
    router.refresh();
  };

  // Grouped into named sections: Explore / Analyze / AI Insights. The first group has no title
  // (`title: undefined`) and renders as a plain continuation of the list.
  // Discovery, Data Profiling, Quality & Integrity, Relationships, Data
  // Lineage and Knowledge Graph read the catalog, so they sit behind the
  // `catalog` module like Schema Explorer itself.
  const allSections: { title?: string; items: NavItem[] }[] = [
    {
      items: [{ href: base, label: "Overview", icon: <DashboardIcon />, module: "dashboard" }],
    },
    {
      title: "Explore",
      items: [
        { href: `${base}/datasources`, label: "Data Sources", icon: <DatasourcesIcon />, module: "datasources" },
        { href: `${base}/discovery`, label: "Discovery", icon: <DiscoveryIcon />, module: "catalog" },
        { href: `${base}/catalog`, label: "Schema Explorer", icon: <CatalogIcon />, module: "catalog" },
        { href: `${base}/profiling`, label: "Data Profiling", icon: <ProfilingIcon />, module: "catalog" },
        { href: `${base}/quality`, label: "Quality & Integrity", icon: <QualityIcon />, module: "catalog" },
        { href: `${base}/relationships`, label: "Relationships", icon: <RelationshipsIcon />, module: "catalog" },
        { href: `${base}/lineage`, label: "Data Lineage", icon: <LineageIcon />, module: "catalog" },
        { href: `${base}/graph`, label: "Knowledge Graph", icon: <GraphIcon />, module: "catalog" },
      ],
    },
    {
      title: "Analyze",
      items: [
        { href: `${base}/sqldev`, label: "SQL Intelligence", icon: <SqlDevIcon />, module: "sqldev" },
        { href: `${base}/kpis`, label: "Business Rules & KPIs", icon: <KpisIcon />, module: "kpis" },
        { href: `${base}/documentation`, label: "Documentation", icon: <DocumentationIcon />, module: "documentation" },
      ],
    },
    {
      // The "Beta" badge on Agents Studio marks the AI section as shipping
      // ahead of the rest of the product's maturity (the autonomous agents of
      // AUTONOMOUS_AGENT.md especially) — the sidebar is where a user sees that.
      title: "AI Insights",
      items: [
        { href: `${base}/agents-studio`, label: "Agents Studio", icon: <AgentsStudioIcon />, module: "agents_studio", beta: true },
        { href: `${base}/agents-workspace`, label: "Agents Workspace", icon: <AgentsWorkspaceIcon />, module: "agents_workspace" },
      ],
    },
  ];

  const sections = allSections
    // Filtered on the caller's permissions (ROLES_AND_PERMISSIONS.md).
    // A module the caller cannot even `view` is
    // absent, never greyed out — a greyed entry advertises a feature we refuse
    // and discloses the project's shape for nothing.
    .map((section) => ({ ...section, items: section.items.filter((item) => can(permissions, item.module, "view")) }))
    .filter((section) => section.items.length > 0);

  if (sidebarHidden) return null;

  return (
    <div
      className={cn(
        "flex h-screen shrink-0 flex-col border-r border-border bg-muted transition-[width] duration-200",
        collapsed ? "w-[68px]" : "w-[250px]"
      )}
    >
      <div className={cn("flex items-center gap-2 p-3.5 pb-2.5", collapsed && "justify-center")}>
        {!collapsed && (
          <Link href="/orgs" className="flex min-w-0 items-center gap-2">
            <Image src="/sourceiq-logo.svg" alt="SourceIQ" width={22} height={22} className="h-[22px] w-[22px] shrink-0" />
            <span className="truncate font-brand text-sm font-bold uppercase tracking-wide text-foreground">SourceIQ</span>
          </Link>
        )}
        <button
          type="button"
          onClick={toggleCollapsed}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-border bg-background text-muted-foreground transition-colors hover:border-primary hover:bg-border hover:text-foreground"
        >
          <CollapseIcon collapsed={collapsed} />
        </button>
      </div>

      <div className={cn("flex flex-col gap-1.5 px-3.5 pb-3.5", collapsed && "items-center px-0")}>
        {!collapsed && (
          <Link
            href={`/orgs/${orgSlug}/projects`}
            className="flex items-center gap-1 truncate text-[11px] font-semibold uppercase tracking-wide text-muted-foreground hover:text-foreground"
          >
            <BackIcon />
            {orgName}
          </Link>
        )}
        <div className={cn("flex min-w-0 items-center justify-between gap-1.5", collapsed && "justify-center")}>
          {collapsed ? (
            <div
              className="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-lg border border-border bg-background text-xs font-bold text-secondary"
              title={projectName}
            >
              {projectName.charAt(0).toUpperCase()}
            </div>
          ) : (
            <>
              <span className="truncate font-brand text-[15px] font-bold tracking-tight text-foreground">
                {projectName}
              </span>
              {can(permissions, "project_settings", "view") && (
                <Link
                  href={`${base}/settings`}
                  aria-label="Project settings"
                  title="Project settings"
                  className="flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-border hover:text-foreground"
                >
                  <SettingsIcon />
                </Link>
              )}
            </>
          )}
        </div>
      </div>

      <div className={cn("h-px bg-border", collapsed ? "mx-3" : "mx-3.5")} />

      {/* No overflow-y-auto here: setting it would force overflow-x to clip
          too (a CSS rule — an axis left "visible" while the other isn't gets
          upgraded to "auto"), cutting off the collapsed-state tooltips below.
          The nav list is a fixed, small set of items (14 max) that always
          fits, so this is a deliberate trade, not an oversight. */}
      <nav className={cn("flex flex-1 flex-col gap-0.5 p-2.5", collapsed && "items-center")}>
        {sections.map((section, sectionIndex) => (
          <div key={section.title ?? "root"} className={cn("flex flex-col gap-0.5", sectionIndex > 0 && "mt-3", collapsed && "items-center")}>
            {/* Section titles are collapsed-state-only icons with no room for
                a text label — same reasoning the logo/wordmark and project
                name already follow when collapsed (§ header above). */}
            {section.title && !collapsed && (
              <p className="px-2.5 pb-0.5 text-[10.5px] font-semibold uppercase tracking-wide text-muted-foreground">
                {section.title}
              </p>
            )}
            {section.items.map((item) => {
              const isActive = item.href === base ? pathname === base : pathname.startsWith(item.href);
              return (
                <div key={item.href} className="group relative">
                  <Link
                    href={item.href}
                    aria-label={item.label}
                    className={cn(
                      "flex items-center gap-2.5 whitespace-nowrap rounded-lg px-2.5 py-2 text-[13.5px] font-medium transition-colors",
                      collapsed && "w-10 justify-center px-0",
                      isActive
                        ? "bg-primary/10 font-semibold text-primary"
                        : "text-muted-foreground hover:bg-border hover:text-foreground"
                    )}
                  >
                    <span className="shrink-0">{item.icon}</span>
                    {!collapsed && <span className="truncate">{item.label}</span>}
                    {!collapsed && item.beta && (
                      <span className="ml-auto rounded-full border border-border px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                        Beta
                      </span>
                    )}
                  </Link>
                  {collapsed && (
                    <span className="pointer-events-none absolute left-full top-1/2 z-20 ml-2 -translate-y-1/2 whitespace-nowrap rounded-md bg-foreground px-2 py-1 text-xs font-semibold text-background opacity-0 transition-opacity group-hover:opacity-100">
                      {item.label}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        ))}
      </nav>

      <div className={cn("flex items-center gap-2 border-t border-border p-2.5", collapsed && "justify-center")}>
        <button
          type="button"
          onClick={handleSignOut}
          aria-label="Sign out"
          title="Sign out"
          className={cn(
            "flex items-center gap-2 rounded-md px-2 py-1.5 text-[12.5px] font-medium text-muted-foreground transition-colors hover:bg-border hover:text-foreground",
            collapsed && "px-1.5"
          )}
        >
          <SignOutIcon />
          {!collapsed && "Sign out"}
        </button>
      </div>
    </div>
  );
}
