import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /discovery — see `requireProjectModule`. Discovery
 * compares a source's object listing with the catalog: both endpoints it reads
 * (`schema-preview`, `tables`) are `catalog: view`, and cataloguing a selection
 * (`introspect`) is `catalog: run` — so the screen belongs to the `catalog`
 * module, like Schema Explorer whose picker it extends.
 */
export default async function DiscoveryLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "catalog");
  return children;
}
