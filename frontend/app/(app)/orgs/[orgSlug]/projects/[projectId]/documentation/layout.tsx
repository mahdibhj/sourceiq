import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /documentation — see `requireProjectModule`. A caller
 * without `documentation: view` gets the not-found page instead of the crash an
 * unhandled 404 used to produce.
 */
export default async function DocumentationLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "documentation");
  return children;
}
