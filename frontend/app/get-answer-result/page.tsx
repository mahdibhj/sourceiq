import { JsonPageSection, JsonTable } from "@/components/ui/json-table";
import { getGetAnswerResult } from "@/lib/actions/agentsWorkspace";

// "See full prompt and answer" — a deliberately
// bare page, same convention as /catalog-data: outside the (app) route group
// on purpose, so it renders with only the root layout (no sidebar/header).
// The prompt stays plain text (it's a string, not structured data); the
// answer renders as a modern table, not a raw
// JSON dump — see components/ui/json-table.tsx. Opened in a new tab from
// Agents Workspace's execution view for a Get Answer node. Reads a
// result that was already computed and cached when the triggering chat
// message was sent (`get_answer_runner.py`) — this page never triggers a new
// LLM call itself. Still behind the same auth middleware as every other
// route, since the underlying data is project-scoped.
export default async function GetAnswerResultPage({
  searchParams,
}: {
  searchParams: Promise<{ session?: string; message?: string; node?: string; loop_index?: string }>;
}) {
  const { session, message, node, loop_index: loopIndexParam } = await searchParams;
  const sessionId = Number(session);
  const messageId = Number(message);
  const nodeId = Number(node);
  const loopIndex = loopIndexParam !== undefined ? Number(loopIndexParam) : undefined;

  if (!sessionId || !messageId || !nodeId) {
    return (
      <main className="mx-auto max-w-4xl p-6">
        <p className="text-sm text-error">session, message and node query params are required.</p>
      </main>
    );
  }

  const result = await getGetAnswerResult(sessionId, messageId, nodeId, loopIndex);
  if (!result.ok) {
    return (
      <main className="mx-auto max-w-4xl p-6">
        <p className="text-sm text-error">{result.error}</p>
      </main>
    );
  }

  // Iteration N of M (real per-iteration Get Answer execution) — a plain
  // heading, no fetch of "how many total" here:
  // this page only ever shows one result, and the Executor's own iteration
  // picker (workflow-execution-view.tsx) is what already knows the total
  // and drives which loop_index this link points to.
  const heading = result.data.loop_index !== null ? `Iteration ${result.data.loop_index + 1}` : "Get Answer result";

  return (
    <main className="mx-auto max-w-4xl space-y-6 p-6">
      <h1 className="text-lg font-semibold text-foreground">{heading}</h1>
      <JsonPageSection title="Prompt">
        <pre className="modern-scrollbar overflow-x-auto rounded-lg border border-border bg-muted p-3 text-sm whitespace-pre-wrap">
          {result.data.prompt}
        </pre>
      </JsonPageSection>
      {result.data.error ? (
        <JsonPageSection title="Error">
          <p className="rounded-lg border border-error/30 bg-error/10 p-3 text-sm text-error">{result.data.error}</p>
        </JsonPageSection>
      ) : (
        <JsonPageSection title="Answer">
          <JsonTable data={result.data.answer} />
        </JsonPageSection>
      )}
    </main>
  );
}
