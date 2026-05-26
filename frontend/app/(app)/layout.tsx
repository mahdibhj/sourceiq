"use client";

import { usePathname } from "next/navigation";
import { AppHeader } from "@/components/app-header";
import { DocumentTitle } from "@/components/document-title";
import { Providers } from "@/components/providers";

// Project routes render their own full-height sidebar shell (ProjectSidebar,
// in the [projectId] layout) in place of the classic top bar — everything
// else (org list, project list, org settings) keeps AppHeader + padded main.
const PROJECT_ROUTE = /^\/orgs\/[^/]+\/projects\/\d+(\/|$)/;

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isProjectRoute = PROJECT_ROUTE.test(pathname);

  return (
    <Providers>
      <DocumentTitle />
      <div className="min-h-screen bg-background">
        {isProjectRoute ? (
          children
        ) : (
          <>
            <AppHeader />
            <main className="p-6">{children}</main>
          </>
        )}
      </div>
    </Providers>
  );
}
