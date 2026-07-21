import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /kpis — see `requireProjectModule`. A caller
 * without `kpis: view` gets the not-found page instead of the crash an
 * unhandled 404 used to produce.
 */
export default async function KpisLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "kpis");
  return children;
}
