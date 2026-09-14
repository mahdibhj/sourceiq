import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /relationships — see `requireProjectModule`. The screen reads
 * the catalog, so it sits behind `catalog: view` exactly like Schema Explorer;
 * without it the caller gets the not-found page, never a crash.
 */
export default async function RelationshipsLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "catalog");
  return children;
}
