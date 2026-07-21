import { DocumentsExplorer } from "./documents-explorer";

export default async function KpiDocumentsPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  return <DocumentsExplorer orgSlug={orgSlug} projectId={Number(projectId)} />;
}
