import { WorkflowCanvas } from "./workflow-canvas";

export default async function WorkflowCanvasPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string; workflowId: string }>;
}) {
  const { orgSlug, projectId, workflowId } = await params;
  return <WorkflowCanvas workflowId={Number(workflowId)} projectId={Number(projectId)} orgSlug={orgSlug} />;
}
