"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import { useDatasources } from "@/hooks/useCatalog";
import { useAgents, useChatSessions, useCreateChatSession, useDeleteChatSession } from "@/hooks/useAgentsWorkspace";

export function AgentsWorkspaceExplorer({ projectId, orgSlug }: { projectId: number; orgSlug: string }) {
  const { data: agents, isLoading: agentsLoading } = useAgents(projectId);
  const { data: datasources, isLoading: datasourcesLoading } = useDatasources(projectId);
  const { data: sessions, isLoading: sessionsLoading } = useChatSessions(projectId);
  const createSession = useCreateChatSession(projectId);
  const deleteSession = useDeleteChatSession(projectId);
  const [agentId, setAgentId] = useState("");
  const [datasourceId, setDatasourceId] = useState("");
  const [startError, setStartError] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const router = useRouter();
  const { sort, toggleSort } = useTableSort<"workflow_name" | "datasource_name" | "updated_at">();

  const base = `/orgs/${orgSlug}/projects/${projectId}/agents-workspace`;

  const handleStart = async () => {
    if (!agentId || !datasourceId) return;
    setStartError(null);
    try {
      const session = await createSession.mutateAsync({ workflow: Number(agentId), datasource: Number(datasourceId) });
      router.push(`${base}/${session.id}`);
    } catch (e) {
      setStartError(e instanceof Error ? e.message : "Failed to start chat.");
    }
  };

  const handleDelete = async (sessionId: number) => {
    setDeleteError(null);
    try {
      await deleteSession.mutateAsync(sessionId);
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : "Failed to delete chat.");
    }
  };

  const loading = agentsLoading || datasourcesLoading;

  return (
    <div className="flex-1 space-y-6 overflow-y-auto p-4">
      <div>
        <h1 className="text-lg font-semibold text-foreground">Agents Workspace</h1>
        <p className="text-sm text-muted-foreground">
          Chat with one of your project&apos;s Agents against a Data Source. Shell only for now — sending a message
          doesn&apos;t run the Agent&apos;s workflow yet, no execution engine exists until a later build step.
        </p>
      </div>

      <div className="max-w-xl space-y-3 rounded-lg border border-border bg-gradient-to-br from-primary/5 to-secondary/5 p-4">
        <h2 className="text-sm font-semibold text-foreground">Start a new chat</h2>
        {loading ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : (
          <>
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Agent</label>
              <Select value={agentId} onChange={(e) => setAgentId(e.target.value)}>
                <option value="">
                  {agents && agents.length > 0 ? "Select an Agent…" : "No eligible Agents yet"}
                </option>
                {agents?.map((agent) => (
                  <option key={agent.id} value={agent.id}>
                    {agent.name}
                  </option>
                ))}
              </Select>
              {agents && agents.length === 0 && (
                <p className="text-xs text-muted-foreground">
                  An Agent must be an active workflow in Agents Studio with a Prompt trigger whose Type is &quot;Explore
                  Data Source.&quot;
                </p>
              )}
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-muted-foreground">Data Source</label>
              <Select value={datasourceId} onChange={(e) => setDatasourceId(e.target.value)}>
                <option value="">
                  {datasources && datasources.length > 0 ? "Select a Data Source…" : "No data sources yet"}
                </option>
                {datasources?.map((datasource) => (
                  <option key={datasource.id} value={datasource.id}>
                    {datasource.name}
                  </option>
                ))}
              </Select>
            </div>
            {startError && <p className="text-sm text-error">{startError}</p>}
            <Button onClick={handleStart} disabled={!agentId || !datasourceId || createSession.isPending}>
              {createSession.isPending ? "Starting…" : "Start chat"}
            </Button>
          </>
        )}
      </div>

      <div className="space-y-2">
        <h2 className="text-sm font-semibold text-foreground">Recent chats</h2>
        {deleteError && <p className="text-sm text-error">{deleteError}</p>}
        {sessionsLoading ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : !sessions || sessions.length === 0 ? (
          <p className="text-sm text-muted-foreground">No chats yet — start one above.</p>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                <tr>
                  <SortableTh sortKey="workflow_name" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                    Agent
                  </SortableTh>
                  <SortableTh sortKey="datasource_name" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                    Data Source
                  </SortableTh>
                  <SortableTh sortKey="updated_at" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                    Updated
                  </SortableTh>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {sortRows(sessions, sort, {
                  workflow_name: (s) => s.workflow_name,
                  datasource_name: (s) => s.datasource_name,
                  updated_at: (s) => s.updated_at,
                }).map((session) => (
                  <tr
                    key={session.id}
                    className="cursor-pointer border-t border-border hover:bg-muted/30"
                    onClick={() => router.push(`${base}/${session.id}`)}
                  >
                    <td className="px-3 py-2 font-medium text-foreground">{session.workflow_name}</td>
                    <td className="px-3 py-2 text-muted-foreground">{session.datasource_name}</td>
                    <td className="px-3 py-2 text-muted-foreground">{new Date(session.updated_at).toLocaleString()}</td>
                    <td className="px-3 py-2 text-right">
                      <button
                        type="button"
                        aria-label={`Delete chat with ${session.workflow_name}`}
                        title="Delete chat"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleDelete(session.id);
                        }}
                        disabled={deleteSession.isPending}
                        className="text-error hover:underline disabled:opacity-50"
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
