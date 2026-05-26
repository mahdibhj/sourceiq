"use client";

import Image from "next/image";
import Link from "next/link";
import { useCurrentUser } from "@/hooks/useAccounts";
import { usePathname } from "next/navigation";
import { LogoutButton } from "@/components/logout-button";
import { useOrganization } from "@/hooks/useOrganizations";
import { useProject } from "@/hooks/useProjects";

function useRouteContext() {
  const pathname = usePathname();
  const segments = pathname.split("/").filter(Boolean);

  const orgSlug = segments[0] === "orgs" ? segments[1] : undefined;
  const projectIdSegment = segments[0] === "orgs" && segments[2] === "projects" ? segments[3] : undefined;
  const projectId = projectIdSegment && /^\d+$/.test(projectIdSegment) ? Number(projectIdSegment) : undefined;

  return { orgSlug, projectId };
}

export function AppHeader() {
  const { orgSlug, projectId } = useRouteContext();
  const { data: organization } = useOrganization(orgSlug);
  const { data: project } = useProject(projectId);
  const { data: currentUser } = useCurrentUser();

  return (
    <header className="flex h-14 items-center justify-between border-b border-border px-4">
      <nav className="flex min-w-0 items-center gap-2 font-brand">
        {/* Logo + wordmark as one branding link, exactly as ProjectSidebar
            pairs them (§1.3) — the two shells should show the same brand, and
            splitting them into two links to /orgs would be a second target for
            the same destination. The breadcrumb starts after the divider. */}
        <Link href="/orgs" className="flex shrink-0 items-center gap-2">
          <Image
            src="/sourceiq-logo.svg"
            alt="SourceIQ"
            width={28}
            height={28}
            className="h-7 w-7 object-contain"
          />
          <span className="font-brand text-sm font-bold uppercase tracking-wide text-foreground">SourceIQ</span>
        </Link>
        <span aria-hidden="true" className="h-5 w-px shrink-0 bg-border" />
        <Link
          href="/orgs"
          className="shrink-0 text-base font-bold tracking-tight text-foreground hover:text-primary"
        >
          Organizations
        </Link>
        {organization && (
          <>
            <span className="shrink-0 text-muted-foreground">/</span>
            <Link
              href={`/orgs/${organization.slug}/projects`}
              className="truncate text-base font-bold tracking-tight text-foreground hover:text-primary"
            >
              {organization.name}
            </Link>
          </>
        )}
        {organization && project && (
          <>
            <span className="shrink-0 text-muted-foreground">/</span>
            <Link
              href={`/orgs/${organization.slug}/projects/${project.id}`}
              className="truncate text-base font-bold tracking-tight text-foreground hover:text-primary"
            >
              {project.name}
            </Link>
          </>
        )}
      </nav>
      <div className="flex items-center gap-3">
        {/* Platform-level reference data, so it lives outside any organization.
            Shown only to super users — the API refuses everyone else, and the
            UI does not advertise what the caller cannot do. */}
        {currentUser?.is_superuser && (
          <Link
            href="/origin-systems"
            className="shrink-0 text-xs font-medium text-muted-foreground hover:text-foreground"
          >
            Origin systems
          </Link>
        )}
        <LogoutButton />
      </div>
    </header>
  );
}
