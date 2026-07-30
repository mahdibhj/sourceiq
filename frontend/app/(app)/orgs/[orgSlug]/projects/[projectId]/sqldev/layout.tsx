import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /sqldev — see `requireProjectModule`. A caller
 * without `sqldev: view` gets the not-found page instead of the crash an
 * unhandled 404 used to produce.
 */
export default async function SqldevLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "sqldev");
  return children;
}
