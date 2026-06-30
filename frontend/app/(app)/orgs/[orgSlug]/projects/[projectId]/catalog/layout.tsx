import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /catalog — see `requireProjectModule`. A caller
 * without `catalog: view` gets the not-found page instead of the crash an
 * unhandled 404 used to produce.
 */
export default async function CatalogLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "catalog");
  return children;
}
