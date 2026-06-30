"use client";

import { Button } from "@/components/ui/button";

/** Shared "AI suggests: ..." block used for DataSource/DsTable/DsColumn — all
 * three have the same description / description_source / ai_description shape,
 * with ai_description holding the AI's latest draft separately so a regenerate
 * never silently overwrites a human's own wording in `description`. */
export function AiDescriptionPanel({
  aiDescription,
  onAccept,
  onRegenerate,
  isAccepting,
  isRegenerating,
  generateLabel = "Generate with AI",
  regenerateLabel = "Regenerate",
}: {
  aiDescription: string;
  onAccept: () => void;
  onRegenerate: () => void;
  isAccepting: boolean;
  isRegenerating: boolean;
  generateLabel?: string;
  regenerateLabel?: string;
}) {
  if (!aiDescription) {
    return (
      <Button variant="secondary" onClick={onRegenerate} disabled={isRegenerating}>
        {isRegenerating ? "Generating…" : generateLabel}
      </Button>
    );
  }

  return (
    <div className="rounded-lg border border-primary/30 bg-primary/5 p-3 text-sm">
      <p className="mb-1 text-xs font-medium text-primary">AI suggests:</p>
      <p className="whitespace-pre-wrap text-foreground">{aiDescription}</p>
      <div className="mt-2 flex gap-2">
        <Button onClick={onAccept} disabled={isAccepting}>
          {isAccepting ? "Accepting…" : "Accept"}
        </Button>
        <Button variant="secondary" onClick={onRegenerate} disabled={isRegenerating}>
          {isRegenerating ? "Regenerating…" : regenerateLabel}
        </Button>
      </div>
    </div>
  );
}
