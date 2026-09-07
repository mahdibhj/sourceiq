import { AgentsWorkspaceExplorer } from "./agents-workspace-explorer";

export default async function AgentsWorkspacePage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  return <AgentsWorkspaceExplorer projectId={Number(projectId)} orgSlug={orgSlug} />;
}
