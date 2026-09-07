"use client";

// Where a JsonTable's "N items" expand pill opens
// — same bare-page convention as /catalog-data, /get-answer-result,
// /execute-query-result (outside the (app) route group, no sidebar/header),
// except this one is client-only: the value it renders was never fetched
// from the API here, it's whatever the opening tab wrote to localStorage
// under the `key` in this page's own URL (see json-table.tsx's
// openInNewWindow) — reading anything else (a server round-trip, a new
// endpoint) would need this exact sub-value to be independently fetchable,
// which most of them aren't (e.g. one Catalog Data node's `columns` array
// filtered a particular way has no id of its own to look up by).
// Unauthenticated `/json-view?key=...` alone reveals nothing — a key with no
// matching localStorage entry (wrong browser, wrong origin, or simply never
// set) just 404s gracefully below.

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { JsonTable, readExpandedJson } from "@/components/ui/json-table";

function JsonViewContent() {
  const key = useSearchParams().get("key");
  const entry = key ? readExpandedJson(key) : null;

  if (!entry) {
    return (
      <main className="mx-auto max-w-3xl p-6">
        <p className="text-sm text-muted-foreground">
          Nothing to show — this link only works in the browser tab it was opened from.
        </p>
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-5xl space-y-4 p-6">
      <h1 className="text-lg font-semibold text-foreground">{entry.title}</h1>
      <JsonTable data={entry.data} />
    </main>
  );
}

export default function JsonViewPage() {
  return (
    <Suspense fallback={null}>
      <JsonViewContent />
    </Suspense>
  );
}
