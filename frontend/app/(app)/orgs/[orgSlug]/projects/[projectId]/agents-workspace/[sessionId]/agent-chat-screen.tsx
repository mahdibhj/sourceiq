"use client";

import Image from "next/image";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { MarkdownContent } from "@/components/ui/markdown-content";
import { cn } from "@/lib/utils/cn";
import { useAnswerChatQuestion, useChatSession, useSendChatMessage } from "@/hooks/useAgentsWorkspace";
import { useSessionSocket } from "@/hooks/useSessionSocket";
import type { AgentChatMessage, AgentChatPendingInterrupt } from "@/types/agentsWorkspace";

// Grows with content up to this height, then scrolls internally — same
// pattern as sqldev/chat-panel.tsx's own auto-grow textarea.
const PROMPT_MAX_HEIGHT_PX = 200;

function SendIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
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

function PaperclipIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M17 7.5 9.5 15a3 3 0 1 0 4.24 4.24l7.07-7.07a5 5 0 1 0-7.07-7.07L6.5 12.34"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function FileIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M4 1.5h5L12.5 5v9a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1v-11a1 1 0 0 1 1-1Z"
        stroke="currentColor"
        strokeWidth="1.1"
        strokeLinejoin="round"
      />
      <path d="M9 1.5V5h3.5" stroke="currentColor" strokeWidth="1.1" strokeLinejoin="round" />
    </svg>
  );
}

function RemoveIcon() {
  return (
    <svg width="10" height="10" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M3 3l10 10M13 3 3 13" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

function CopyIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="5.5" y="5.5" width="8" height="8" rx="1.5" stroke="currentColor" strokeWidth="1.2" />
      <path d="M3.5 10.5v-6a1.5 1.5 0 0 1 1.5-1.5h6" stroke="currentColor" strokeWidth="1.2" />
    </svg>
  );
}

function CheckIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M3.5 8.5 6.5 11.5 12.5 4.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function ArrowDownIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path d="M12 5v14M12 19l-6-6M12 19l6-6" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function UserIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <path
        d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm-7 9a7 7 0 0 1 14 0"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

// Avatar shared by both roles — assistant gets the gradient brand treatment,
// user gets a flat muted circle, same visual hierarchy the rest of this
// app's gradients already establish for "primary/active" vs. "neutral".
// `active` (assistant only) adds a soft breathing halo behind it while a
// reply is actually being worked on, so the avatar itself — not just the
// text next to it — reads as "live".
function Avatar({ role, active = false }: { role: "user" | "assistant"; active?: boolean }) {
  return (
    <div className="relative flex h-7 w-7 shrink-0 items-center justify-center">
      {active && (
        <span className="chat-avatar-glow absolute inset-0 rounded-full bg-gradient-to-br from-primary to-secondary" />
      )}
      <div
        className={cn(
          "relative flex h-7 w-7 items-center justify-center rounded-full",
          role === "assistant"
            ? "bg-gradient-to-br from-primary to-secondary text-primary-foreground"
            : "bg-muted text-muted-foreground"
        )}
      >
        {role === "assistant" ? (
          <Image src="/sourceiq-logo.svg" alt="" width={18} height={18} className="h-[18px] w-[18px] object-contain" />
        ) : (
          <UserIcon />
        )}
      </div>
    </div>
  );
}

// Ticks once a second while `sinceIso` is in the (recent) past — drives the
// "thinking" bubble's elapsed-time readout so a real 30-90s run reads as
// visibly alive and progressing, not a frozen animation.
function useElapsedSeconds(sinceIso: string) {
  const [elapsed, setElapsed] = useState(() => Math.max(0, Math.floor((Date.now() - new Date(sinceIso).getTime()) / 1000)));
  useEffect(() => {
    const tick = () => setElapsed(Math.max(0, Math.floor((Date.now() - new Date(sinceIso).getTime()) / 1000)));
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [sinceIso]);
  return elapsed;
}

function formatElapsed(totalSeconds: number) {
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}m ${seconds}s`;
}

function formatTimestamp(iso: string) {
  return new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

// Copies an assistant reply's raw content — only shown on hover so it
// doesn't compete with the message itself, and flips to a checkmark for a
// beat so the click has visible confirmation (clipboard writes are silent
// otherwise).
function CopyButton({ content }: { content: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      aria-label={copied ? "Copied" : "Copy message"}
      title={copied ? "Copied" : "Copy message"}
      onClick={async (e) => {
        e.stopPropagation();
        await navigator.clipboard.writeText(content);
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }}
      className={cn(
        "flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-muted-foreground opacity-0 transition-all",
        "group-hover:opacity-100 hover:bg-muted hover:text-foreground",
        copied && "opacity-100 text-success"
      )}
    >
      {copied ? <CheckIcon /> : <CopyIcon />}
    </button>
  );
}

export function AgentChatScreen({
  sessionId,
  projectId,
  orgSlug,
}: {
  sessionId: number;
  projectId: number;
  orgSlug: string;
}) {
  // Real-time push: the socket invalidates the session query
  // the instant the run moves; `connected` switches useChatSession's fallback
  // poll off while it's live, back on if it drops.
  const { connected: socketConnected, streamingText } = useSessionSocket(sessionId);
  const { data: session, isLoading, error } = useChatSession(sessionId, socketConnected);
  const sendMessage = useSendChatMessage(sessionId);
  const answerQuestion = useAnswerChatQuestion(sessionId);
  const router = useRouter();
  const [draft, setDraft] = useState("");
  const [pendingFiles, setPendingFiles] = useState<File[]>([]);
  const [sendError, setSendError] = useState<string | null>(null);
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number; messageId: number } | null>(null);
  const [isNearBottom, setIsNearBottom] = useState(true);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!contextMenu) return;
    const close = () => setContextMenu(null);
    window.addEventListener("click", close);
    return () => window.removeEventListener("click", close);
  }, [contextMenu]);

  // Only auto-follows new content while the user is already near the
  // bottom — scrolling up to reread earlier steps shouldn't get yanked back
  // down every time a polling tick updates `current_step` or a new message
  // lands. A "Jump to latest" pill (below) covers the rest.
  const messageCount = session?.messages.length ?? 0;
  useEffect(() => {
    if (isNearBottom) messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messageCount, isNearBottom]);

  const handleMessagesScroll = () => {
    const el = scrollContainerRef.current;
    if (!el) return;
    setIsNearBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 80);
  };

  const jumpToLatest = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    setIsNearBottom(true);
  };

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    const contentFits = el.scrollHeight <= PROMPT_MAX_HEIGHT_PX;
    el.style.height = `${contentFits ? el.scrollHeight : PROMPT_MAX_HEIGHT_PX}px`;
    el.style.overflowY = contentFits ? "hidden" : "auto";
  }, [draft]);

  const base = `/orgs/${orgSlug}/projects/${projectId}/agents-workspace`;

  const handleSend = async () => {
    if ((!draft.trim() && pendingFiles.length === 0) || sendMessage.isPending) return;
    setSendError(null);
    const content = draft.trim();
    const files = pendingFiles;
    try {
      await sendMessage.mutateAsync({ content, files });
      setDraft("");
      setPendingFiles([]);
    } catch (e) {
      setSendError(e instanceof Error ? e.message : "Failed to send message.");
    }
  };

  const handleFilePick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    setPendingFiles((prev) => [...prev, ...files]);
    e.target.value = "";
  };

  const removePendingFile = (index: number) => {
    setPendingFiles((prev) => prev.filter((_, i) => i !== index));
  };

  if (isLoading) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  if (error || !session) return <p className="p-4 text-sm text-error">Failed to load this chat.</p>;

  return (
    <div className="flex h-full flex-col gap-3">
      <div className="flex items-center justify-between rounded-xl border border-border bg-gradient-to-r from-primary/10 via-secondary/5 to-transparent p-4 shadow-sm">
        <div className="min-w-0">
          <Link
            href={base}
            className="group inline-flex items-center gap-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
          >
            <span className="transition-transform group-hover:-translate-x-0.5">←</span>
            <span className="group-hover:underline">Agents Workspace</span>
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <h1 className="truncate text-lg font-semibold text-foreground">{session.workflow_name}</h1>
            <span className="rounded-full border border-secondary/30 bg-secondary/10 px-2.5 py-0.5 text-xs font-medium text-secondary">
              {session.datasource_name}
            </span>
            {sendMessage.isPending || session.messages.some((m) => m.status === "pending_workflow_result") ? (
              <span className="flex items-center gap-1.5 rounded-full border border-primary/30 bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary">
                <span className="relative flex h-1.5 w-1.5">
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-primary opacity-75" />
                  <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-primary" />
                </span>
                Running
              </span>
            ) : null}
          </div>
        </div>
      </div>

      <div className="relative flex-1 overflow-hidden rounded-xl border border-border bg-muted/10">
        <div
          ref={scrollContainerRef}
          onScroll={handleMessagesScroll}
          className="modern-scrollbar h-full space-y-3 overflow-y-auto p-4"
        >
          {session.messages.length === 0 && (
            <p className="text-sm text-muted-foreground">Say hello to get started.</p>
          )}
          {session.messages.map((message) => (
            <MessageBubble
              // Re-keying on status makes the bubble remount (and replay its
              // entrance animation) the moment a pending reply flips to
              // final — the "thinking" bubble doesn't just swap content in
              // place, it visibly settles into the real answer.
              key={`${message.id}-${message.status}`}
              message={message}
              streamingText={streamingText}
              onAnswer={(answer) =>
                message.pending_interrupt &&
                answerQuestion.mutate({ runId: message.pending_interrupt.run_id, answer })
              }
              answerPending={answerQuestion.isPending}
              onContextMenu={
                message.role === "user"
                  ? (e) => {
                      e.preventDefault();
                      setContextMenu({ x: e.clientX, y: e.clientY, messageId: message.id });
                    }
                  : undefined
              }
            />
          ))}
          {sendMessage.isPending && (
            <div className="chat-message-in flex items-end gap-2">
              <Avatar role="assistant" active />
              <ThinkingIndicator label="Sending…" />
            </div>
          )}
          <div ref={messagesEndRef} />
        </div>

        {!isNearBottom && (
          <button
            type="button"
            onClick={jumpToLatest}
            className="chat-message-in absolute bottom-3 left-1/2 flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-border bg-background px-3 py-1.5 text-xs font-medium text-foreground shadow-md transition-transform hover:-translate-y-0.5 hover:shadow-lg"
          >
            Jump to latest
            <ArrowDownIcon />
          </button>
        )}
      </div>

      {sendError && <p className="text-sm text-error">{sendError}</p>}

      {pendingFiles.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {pendingFiles.map((file, index) => (
            <span
              key={`${file.name}-${index}`}
              className="chat-message-in flex items-center gap-1.5 rounded-full border border-border bg-background px-2.5 py-1 text-xs text-foreground"
            >
              <FileIcon />
              {file.name}
              <button
                type="button"
                aria-label={`Remove ${file.name}`}
                onClick={() => removePendingFile(index)}
                className="text-muted-foreground transition-colors hover:text-error"
              >
                <RemoveIcon />
              </button>
            </span>
          ))}
        </div>
      )}

      <div className="relative rounded-xl transition-shadow focus-within:shadow-[0_0_0_3px_rgba(41,181,232,0.15)]">
        <input ref={fileInputRef} type="file" multiple className="hidden" onChange={handleFilePick} />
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
          placeholder="Message this Agent…"
          style={{ maxHeight: PROMPT_MAX_HEIGHT_PX }}
          className="modern-scrollbar w-full resize-none rounded-xl border border-border bg-background py-3 pl-4 pr-24 text-sm text-foreground shadow-sm transition-colors focus:outline-none focus:ring-2 focus:ring-primary"
        />
        <div className="absolute bottom-2 right-2 flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            aria-label="Attach files"
            title="Attach files"
            className="flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground transition-all hover:bg-muted hover:text-foreground active:scale-90"
          >
            <PaperclipIcon />
          </button>
          <button
            type="button"
            onClick={handleSend}
            disabled={sendMessage.isPending || (!draft.trim() && pendingFiles.length === 0)}
            aria-label="Send"
            className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-primary to-secondary text-primary-foreground shadow-sm transition-all hover:scale-105 hover:opacity-90 active:scale-95 disabled:pointer-events-none disabled:scale-100 disabled:opacity-50"
          >
            <SendIcon />
          </button>
        </div>
      </div>

      {contextMenu && (
        <div
          data-testid="chat-context-menu"
          className="chat-message-in fixed z-50 min-w-[160px] rounded-lg border border-border bg-background py-1 text-sm shadow-lg"
          style={{ top: contextMenu.y, left: contextMenu.x }}
          onClick={(e) => e.stopPropagation()}
        >
          <button
            type="button"
            data-testid="context-menu-see-workflow"
            className="block w-full px-3 py-1.5 text-left text-foreground hover:bg-muted"
            onClick={() => {
              router.push(`${base}/${sessionId}/execution/${contextMenu.messageId}`);
              setContextMenu(null);
            }}
          >
            See Workflow
          </button>
        </div>
      )}
    </div>
  );
}

// The chat user's answer control for a paused ask_user node.
// Free text -> a textarea + Send; single/multi choice -> selectable options.
function AskUserBubble({
  interrupt,
  onAnswer,
  pending,
}: {
  interrupt: AgentChatPendingInterrupt;
  onAnswer?: (answer: string | string[]) => void;
  pending?: boolean;
}) {
  const [text, setText] = useState("");
  const [selected, setSelected] = useState<string[]>([]);

  const toggleMulti = (choice: string) =>
    setSelected((prev) => (prev.includes(choice) ? prev.filter((c) => c !== choice) : [...prev, choice]));

  return (
    <div
      data-testid="chat-ask-user"
      className="max-w-[75%] space-y-2 rounded-2xl border border-primary/20 bg-gradient-to-br from-primary/10 to-secondary/5 px-4 py-3 text-foreground shadow-sm"
    >
      <p className="whitespace-pre-wrap text-sm font-medium" data-testid="chat-ask-user-question">
        {interrupt.question}
      </p>
      {interrupt.answer_mode === "free_text" ? (
        <div className="space-y-2">
          <textarea
            data-testid="chat-ask-user-text"
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={2}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
          <button
            type="button"
            data-testid="chat-ask-user-submit"
            disabled={pending || !text.trim()}
            onClick={() => onAnswer?.(text.trim())}
            className="rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:opacity-50"
          >
            Send answer
          </button>
        </div>
      ) : interrupt.answer_mode === "single_choice" ? (
        <div className="flex flex-wrap gap-1.5">
          {interrupt.choices.map((choice) => (
            <button
              key={choice}
              type="button"
              data-testid="chat-ask-user-choice"
              disabled={pending}
              onClick={() => onAnswer?.(choice)}
              className="rounded-full border border-border bg-background px-3 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-primary hover:text-primary-foreground disabled:opacity-50"
            >
              {choice}
            </button>
          ))}
        </div>
      ) : (
        <div className="space-y-2">
          <div className="flex flex-wrap gap-1.5">
            {interrupt.choices.map((choice) => (
              <button
                key={choice}
                type="button"
                data-testid="chat-ask-user-choice"
                disabled={pending}
                onClick={() => toggleMulti(choice)}
                className={cn(
                  "rounded-full border px-3 py-1.5 text-xs font-medium transition-colors disabled:opacity-50",
                  selected.includes(choice)
                    ? "border-primary bg-primary text-primary-foreground"
                    : "border-border bg-background text-foreground hover:bg-muted"
                )}
              >
                {choice}
              </button>
            ))}
          </div>
          <button
            type="button"
            data-testid="chat-ask-user-submit"
            disabled={pending || selected.length === 0}
            onClick={() => onAnswer?.(selected)}
            className="rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:opacity-50"
          >
            Send answer
          </button>
        </div>
      )}
    </div>
  );
}

function MessageBubble({
  message,
  streamingText,
  onContextMenu,
  onAnswer,
  answerPending,
}: {
  message: AgentChatMessage;
  streamingText?: string;
  onContextMenu?: (e: React.MouseEvent) => void;
  onAnswer?: (answer: string | string[]) => void;
  answerPending?: boolean;
}) {
  const isAssistant = message.role === "assistant";
  // The run paused at an ask_user node — render the question
  // and an answer control; answering resumes the run.
  if (isAssistant && message.status === "pending_user_input" && message.pending_interrupt) {
    return (
      <div className="chat-message-in flex items-end gap-2">
        <Avatar role="assistant" active />
        <AskUserBubble interrupt={message.pending_interrupt} onAnswer={onAnswer} pending={answerPending} />
      </div>
    );
  }
  // The workflow's real "final step" result is still being resolved —
  // content is blank while this holds, so show a live "thinking" bubble
  // narrating whatever get_answer_runner.py is currently doing
  // (message.current_step) instead of an empty bubble, until useChatSession's polling picks up the
  // real content and this flips to "final".
  if (isAssistant && message.status === "pending_workflow_result") {
    // The final Get Answer node is streaming its reply: render the
    // text accumulated from `token` events live, with a blinking caret, instead
    // of the "thinking" bubble. Once the run completes, the fetched final
    // content replaces this (the message flips to "final"). Before any token
    // arrives — or for a non-streaming final node — the thinking bubble stays.
    if (streamingText) {
      return (
        <div className="chat-message-in flex items-end gap-2">
          <Avatar role="assistant" active />
          <div
            data-testid="chat-message-streaming"
            className="min-w-0 max-w-[75%] space-y-1.5 rounded-2xl border border-primary/20 bg-gradient-to-br from-primary/10 to-secondary/5 px-4 py-2.5 text-foreground shadow-sm"
          >
            <MarkdownContent content={streamingText} />
            <span className="ml-0.5 inline-block h-3.5 w-1.5 animate-pulse rounded-sm bg-primary align-text-bottom" />
          </div>
        </div>
      );
    }
    return (
      <div className="chat-message-in flex items-end gap-2">
        <Avatar role="assistant" active />
        <ThinkingIndicator testId="chat-message-pending" label={message.current_step} since={message.created_at} />
      </div>
    );
  }
  return (
    <div className={cn("chat-message-in group flex items-end gap-2", !isAssistant && "flex-row-reverse")}>
      <Avatar role={message.role} />
      <div className={cn("min-w-0 max-w-[75%] space-y-1", !isAssistant && "flex flex-col items-end")}>
        <div className="flex items-center gap-1">
          <div
            data-testid={`chat-message-${message.role}`}
            onContextMenu={onContextMenu}
            className={cn(
              "space-y-1.5 rounded-2xl px-4 py-2.5 shadow-sm transition-shadow duration-200 group-hover:shadow-md",
              isAssistant
                ? "border border-primary/20 bg-gradient-to-br from-primary/10 to-secondary/5 text-foreground"
                : "bg-primary text-primary-foreground"
            )}
          >
            {message.content &&
              (isAssistant ? (
                <MarkdownContent content={message.content} />
              ) : (
                <p className="whitespace-pre-wrap text-sm">{message.content}</p>
              ))}
            {message.attachments.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {message.attachments.map((attachment) => (
                  <a
                    key={attachment.id}
                    href={attachment.file}
                    target="_blank"
                    rel="noreferrer"
                    className={cn(
                      "flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs hover:underline",
                      isAssistant
                        ? "border-primary/30 bg-background/60 text-foreground"
                        : "border-primary-foreground/30 bg-primary-foreground/10 text-primary-foreground"
                    )}
                  >
                    <FileIcon />
                    {attachment.original_filename}
                  </a>
                ))}
              </div>
            )}
          </div>
          {isAssistant && message.content && <CopyButton content={message.content} />}
        </div>
        <p className="px-1 text-[11px] text-muted-foreground">{formatTimestamp(message.created_at)}</p>
      </div>
    </div>
  );
}

// The brief pre-send window has no message/current_step yet (`since` and
// `label` are both optional then) — a plain pulse with a fixed label. Once a
// real assistant reply exists (`status: "pending_workflow_result"`),
// `label`/`since` narrate exactly what get_answer_runner.py is doing right
// now and how long it's been running — a real run can take 30-90+ seconds,
// and a plain 3-dot bounce gives no sign anything is actually progressing.
function ThinkingIndicator({
  testId = "chat-thinking-indicator",
  label,
  since,
}: {
  testId?: string;
  label?: string;
  since?: string;
}) {
  const elapsed = useElapsedSeconds(since ?? new Date().toISOString());
  const displayLabel = label || "Thinking…";
  return (
    <div
      data-testid={testId}
      className="flex w-fit max-w-[75%] items-center gap-3 rounded-2xl border border-primary/20 bg-gradient-to-br from-primary/10 to-secondary/5 px-4 py-3 shadow-sm"
    >
      <span className="relative flex h-2.5 w-2.5 shrink-0">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-primary opacity-75" />
        <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-primary" />
      </span>
      <div className="min-w-0">
        {/* Re-keyed on the label itself so each new step narration replays
            the fade-in — a visible cue that the run actually moved forward,
            not just a label swapped in place. */}
        <p key={displayLabel} data-testid="chat-thinking-step" className="chat-message-in truncate text-sm text-foreground">
          {displayLabel}
        </p>
        <div className="mt-1.5 flex items-center gap-2">
          <span className="relative h-1 w-20 overflow-hidden rounded-full bg-primary/15">
            <span className="chat-shimmer-bar absolute inset-y-0 left-0 w-1/3 rounded-full bg-gradient-to-r from-primary/40 via-primary to-secondary/60" />
          </span>
          {since && <p className="text-xs text-muted-foreground">{formatElapsed(elapsed)}</p>}
        </div>
      </div>
    </div>
  );
}
