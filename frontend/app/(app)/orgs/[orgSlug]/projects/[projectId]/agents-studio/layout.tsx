import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /agents-studio — see `requireProjectModule`. A caller
 * without `agents_studio: view` gets the not-found page instead of the crash an
 * unhandled 404 used to produce.
 */
export default async function AgentsStudioLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "agents_studio");
  return children;
}
