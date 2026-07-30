"use client";

import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils/cn";
import type { QueryExecMessage } from "@/types/sqldev";

// Grows with content up to this height, then scrolls internally instead of
// pushing the rest of the panel around.
const PROMPT_MAX_HEIGHT_PX = 200;

// Rounded-stroke arrow-up — ChatGPT's own send-button language.
function SendIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M12 19V5M12 5l-6 6M12 5l6 6"
        stroke="currentColor"
        strokeWidth="2.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** Genuinely conversational — the one screen in this app with a real chat
 * history, unlike every other agent's single-shot Accept/Regenerate/Edit
 * panel (DATASOURCE_DOC_AGENTS.md §"Shared foundations" #3). */
export function ChatPanel({
  messages,
  onSend,
  sending,
  error,
}: {
  messages: QueryExecMessage[];
  onSend: (message: string) => void;
  sending: boolean;
  error: string | null;
}) {
  const [draft, setDraft] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    const contentFits = el.scrollHeight <= PROMPT_MAX_HEIGHT_PX;
    el.style.height = `${contentFits ? el.scrollHeight : PROMPT_MAX_HEIGHT_PX}px`;
    // Only reserve scrollbar space once content actually exceeds the cap —
    // otherwise `overflow-y-auto` alone still renders a track on some
    // browsers (Windows Chrome/Edge) even when nothing needs to scroll.
    el.style.overflowY = contentFits ? "hidden" : "auto";
  }, [draft]);

  const handleSend = () => {
    if (!draft.trim() || sending) return;
    onSend(draft.trim());
    setDraft("");
  };

  return (
    <div className="flex h-full flex-col gap-2">
      <div className="modern-scrollbar flex-1 space-y-2 overflow-y-auto rounded-lg border border-border bg-muted/20 p-3">
        {messages.length === 0 && <p className="text-xs text-muted-foreground">No messages yet.</p>}
        {messages.map((message) => (
          <div
            key={message.id}
            className={cn(
              "max-w-[85%] whitespace-pre-wrap rounded-lg px-3 py-2 text-xs",
              message.role === "assistant"
                ? "bg-primary/10 text-foreground"
                : "ml-auto bg-primary text-primary-foreground"
            )}
          >
            {message.content}
          </div>
        ))}
        {sending && <p className="text-xs text-muted-foreground">Thinking…</p>}
      </div>
      {error && <p className="text-xs text-error">{error}</p>}
      <div className="relative">
        <textarea
          ref={textareaRef}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              handleSend();
            }
          }}
          rows={2}
          placeholder="Ask the AI to adjust the query…"
          style={{ maxHeight: PROMPT_MAX_HEIGHT_PX }}
          className="modern-scrollbar w-full resize-none rounded-lg border border-border bg-background py-2 pl-3 pr-12 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
        />
        <button
          type="button"
          onClick={handleSend}
          disabled={sending || !draft.trim()}
          aria-label="Send"
          className="absolute bottom-2 right-2 flex h-8 w-8 items-center justify-center rounded-full bg-primary text-primary-foreground transition-opacity hover:opacity-90 disabled:pointer-events-none disabled:opacity-50"
        >
          <SendIcon />
        </button>
      </div>
    </div>
  );
}
