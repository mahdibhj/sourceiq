import { JsonPageSection, JsonTable } from "@/components/ui/json-table";
import { getExecuteQueryResult } from "@/lib/actions/agentsWorkspace";

// "See all data" for Execute Query's Result section — same bare-page convention as /catalog-data and
// /get-answer-result: outside the (app) route group, no sidebar/header.
// `result` is already columns+rows shaped (PreviewSample) — zipped into an
// array of records here so it renders through the same JsonTable every other
// bare page uses, not a raw JSON dump. Opened in
// a new tab from Agents Workspace's execution view for an Execute Query
// node. Reads a result that was already computed
// and cached when the triggering chat message was sent
// (`get_answer_runner.py`) — this page never re-runs the query itself.
// Still behind the same auth middleware as every other route, since the
// underlying data is project-scoped.
export default async function ExecuteQueryResultPage({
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
      <main className="mx-auto max-w-5xl p-6">
        <p className="text-sm text-error">session, message and node query params are required.</p>
      </main>
    );
  }

  const result = await getExecuteQueryResult(sessionId, messageId, nodeId, loopIndex);
  if (!result.ok) {
    return (
      <main className="mx-auto max-w-5xl p-6">
        <p className="text-sm text-error">{result.error}</p>
      </main>
    );
  }

  const heading = result.data.loop_index !== null ? `Iteration ${result.data.loop_index + 1}` : "Execute Query result";
  const preview = result.data.result;
  const rows = preview ? preview.rows.map((row) => Object.fromEntries(preview.columns.map((col, i) => [col, row[i]]))) : [];
  const caption = preview
    ? `${preview.row_count} row${preview.row_count === 1 ? "" : "s"}${preview.truncated ? " (truncated)" : ""}`
    : undefined;

  return (
    <main className="mx-auto max-w-5xl space-y-6 p-6">
      <h1 className="text-lg font-semibold text-foreground">{heading}</h1>
      <JsonPageSection title="Query">
        <pre className="modern-scrollbar overflow-x-auto rounded-lg border border-border bg-muted p-3 text-sm whitespace-pre-wrap">
          {result.data.query}
        </pre>
      </JsonPageSection>
      {result.data.error ? (
        <JsonPageSection title="Error">
          <p className="rounded-lg border border-error/30 bg-error/10 p-3 text-sm text-error">{result.data.error}</p>
        </JsonPageSection>
      ) : (
        <JsonPageSection title="Result">
          <JsonTable data={rows} caption={caption} />
        </JsonPageSection>
      )}
    </main>
  );
}
