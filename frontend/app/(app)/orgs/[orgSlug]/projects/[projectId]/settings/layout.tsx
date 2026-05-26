import { requireProjectModule } from "@/lib/auth/require-module";

/**
 * Guards every route under /settings — see `requireProjectModule`. A caller
 * without `project_settings: view` gets the not-found page instead of the crash an
 * unhandled 404 used to produce.
 */
export default async function SettingsLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  await requireProjectModule(params, "project_settings");
  return children;
}
