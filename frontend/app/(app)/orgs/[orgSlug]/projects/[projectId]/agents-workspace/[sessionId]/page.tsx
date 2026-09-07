import { AgentChatScreen } from "./agent-chat-screen";

export default async function AgentChatSessionPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string; sessionId: string }>;
}) {
  const { orgSlug, projectId, sessionId } = await params;
  return <AgentChatScreen sessionId={Number(sessionId)} projectId={Number(projectId)} orgSlug={orgSlug} />;
}
