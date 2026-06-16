import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /datasources — see `requireProjectModule`. A caller
 * without `datasources: view` gets the not-found page instead of the crash an
 * unhandled 404 used to produce.
 */
export default async function DatasourcesLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "datasources");
  return children;
}
