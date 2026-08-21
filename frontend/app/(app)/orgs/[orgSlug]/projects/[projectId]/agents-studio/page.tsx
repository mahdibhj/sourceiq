import { AgentsStudioExplorer } from "./agents-studio-explorer";

export default async function AgentsStudioPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  return <AgentsStudioExplorer projectId={Number(projectId)} orgSlug={orgSlug} />;
}
