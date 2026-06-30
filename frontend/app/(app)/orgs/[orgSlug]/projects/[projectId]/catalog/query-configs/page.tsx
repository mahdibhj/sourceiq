import { QueryConfigsExplorer } from "./query-configs-explorer";

export default async function QueryConfigsPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { projectId } = await params;
  return <QueryConfigsExplorer projectId={Number(projectId)} />;
}
