import { SqldevWorkspace } from "./sqldev-workspace";

export default async function SqldevPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { projectId } = await params;
  return <SqldevWorkspace projectId={Number(projectId)} />;
}
