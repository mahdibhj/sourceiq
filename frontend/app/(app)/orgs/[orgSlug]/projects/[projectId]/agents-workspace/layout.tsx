import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /agents-workspace — see `requireProjectModule`. A caller
 * without `agents_workspace: view` gets the not-found page instead of the crash an
 * unhandled 404 used to produce.
 */
export default async function AgentsWorkspaceLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "agents_workspace");
  return children;
}
