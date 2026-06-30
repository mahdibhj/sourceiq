import { CatalogExplorer } from "./catalog-explorer";

export default async function CatalogPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { projectId } = await params;
  return <CatalogExplorer projectId={Number(projectId)} />;
}
