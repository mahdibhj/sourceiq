import { GraphExplorer } from "./graph-explorer";

export default async function GraphPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  return <GraphExplorer orgSlug={orgSlug} projectId={Number(projectId)} />;
}
