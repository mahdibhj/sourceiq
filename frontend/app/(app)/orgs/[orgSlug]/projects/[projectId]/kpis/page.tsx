import { KpisExplorer } from "./kpis-explorer";

export default async function KpisPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  return <KpisExplorer orgSlug={orgSlug} projectId={Number(projectId)} />;
}
