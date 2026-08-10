import { DocumentationExplorer } from "./documentation-explorer";

export default async function DocumentationPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  return <DocumentationExplorer projectId={Number(projectId)} orgSlug={orgSlug} />;
}
