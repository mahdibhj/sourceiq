import { DocumentEditor } from "./document-editor";

export default async function DocumentEditorPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string; documentId: string }>;
}) {
  const { orgSlug, projectId, documentId } = await params;
  return (
    <DocumentEditor
      documentId={Number(documentId)}
      projectId={Number(projectId)}
      base={`/orgs/${orgSlug}/projects/${projectId}`}
    />
  );
}
