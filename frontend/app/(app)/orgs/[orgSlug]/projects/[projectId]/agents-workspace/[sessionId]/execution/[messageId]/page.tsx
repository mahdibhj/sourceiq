import { WorkflowExecutionView } from "./workflow-execution-view";

export default async function AgentExecutionPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string; sessionId: string; messageId: string }>;
}) {
  const { orgSlug, projectId, sessionId, messageId } = await params;
  return (
    <WorkflowExecutionView
      sessionId={Number(sessionId)}
      messageId={Number(messageId)}
      projectId={Number(projectId)}
      orgSlug={orgSlug}
    />
  );
}
