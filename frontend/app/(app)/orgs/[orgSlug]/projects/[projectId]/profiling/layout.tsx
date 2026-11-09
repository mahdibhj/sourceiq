import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /profiling — see `requireProjectModule`. Profiling
 * lives on the catalog (`DsTable.row_count`, `DsColumn.profiling_stats`), so the
 * screen sits behind `catalog: view` like Schema Explorer; running profiling
 * additionally needs `catalog: run`, checked by the page and by the API.
 */
export default async function ProfilingLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "catalog");
  return children;
}
