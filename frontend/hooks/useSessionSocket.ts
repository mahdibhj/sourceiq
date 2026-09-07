import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

// Real-time session socket — the browser end of the WebSocket the backend
// broadcasts run events on. It replaces blind time-
// based polling with push: the backend fans `node_started`/`node_finished`/
// `current_step`/`interrupt_requested`/`run_completed`/`run_failed` onto the
// session's Channels group the instant they happen, and this hook turns each
// one into a refetch of the session query. Reconstructing messages from the
// events themselves would be fragile (the cache could drift from the DB); so
// the socket only says "something changed, re-read the truth", and the existing
// getChatSession stays the single source of that truth.
//
// Auth: the URL is origin-relative, so behind the Traefik proxy (the app's
// single origin) the page and `/ws/*` share one origin and the browser sends
// the httpOnly `access_token` cookie on the handshake automatically — no token
// is ever exposed to page JS (see agents_realtime/auth.py). Reached directly on
// :3000 (the fallback port) there is no `/ws` route, the socket never opens,
// `connected` stays false, and useChatSession's polling keeps things working —
// real-time is simply a Traefik-only enhancement, never a requirement.
//
// Streaming: the final Get Answer node, when flagged, arrives as a
// burst of `token` events rather than one `run_completed`. Those are NOT turned
// into refetches (dozens per reply would hammer the server) — instead each
// delta is accumulated into `streamingText`, which the chat screen renders live
// in the pending assistant bubble. The run's `run_completed` then invalidates
// once, and the fetched final content (already persisted by the streaming
// executor) takes over. `streamingText` resets on the next `run_started`, so it
// stays visible across the brief gap until that refetch lands (no empty flash).
//
// Returns `connected` (so useChatSession can switch its poll off while the push
// channel is live) and `streamingText` (the live reply-in-progress).

const PING_INTERVAL_MS = 25_000; // keep-alive; the consumer answers `ping`→`pong`
const MAX_BACKOFF_MS = 30_000;

function sessionSocketUrl(sessionId: number): string | null {
  if (typeof window === "undefined") return null;
  const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${window.location.host}/ws/agents-workspace/sessions/${sessionId}/`;
}

export function useSessionSocket(sessionId: number) {
  const queryClient = useQueryClient();
  const [connected, setConnected] = useState(false);
  const [streamingText, setStreamingText] = useState("");

  // Refs so the reconnect loop isn't torn down and rebuilt on every render.
  const socketRef = useRef<WebSocket | null>(null);
  const pingRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const reconnectRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const attemptsRef = useRef(0);
  const closedByUsRef = useRef(false);

  useEffect(() => {
    closedByUsRef.current = false;

    const clearTimers = () => {
      if (pingRef.current) clearInterval(pingRef.current);
      if (reconnectRef.current) clearTimeout(reconnectRef.current);
      pingRef.current = null;
      reconnectRef.current = null;
    };

    const connect = () => {
      const url = sessionSocketUrl(sessionId);
      if (url === null) return; // SSR — never opens a socket

      const socket = new WebSocket(url);
      socketRef.current = socket;

      socket.onopen = () => {
        attemptsRef.current = 0;
        setConnected(true);
        pingRef.current = setInterval(() => {
          if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "ping" }));
        }, PING_INTERVAL_MS);
      };

      socket.onmessage = (event) => {
        let data: { type?: string; text?: string };
        try {
          data = JSON.parse(event.data);
        } catch {
          return; // ignore non-JSON frames (nothing the backend sends is)
        }
        if (data.type === "pong") return;
        // A streaming reply's tokens: accumulate live, never refetch —
        // one refetch per delta would hammer the server. The chat screen renders
        // `streamingText` in the pending bubble until run_completed's own
        // invalidate brings in the persisted final content.
        if (data.type === "token") {
          setStreamingText((prev) => prev + (data.text ?? ""));
          return;
        }
        // A fresh run — clear any prior reply-in-progress before its own tokens
        // (if any) start arriving.
        if (data.type === "run_started") setStreamingText("");
        // Any real run event means the session's server state moved — re-read
        // it. Covers progress (current_step), pauses (pending_user_input +
        // pending_interrupt) and completion (final content) uniformly.
        queryClient.invalidateQueries({ queryKey: ["agent-chat-session", sessionId] });
      };

      socket.onclose = () => {
        setConnected(false);
        if (pingRef.current) clearInterval(pingRef.current);
        pingRef.current = null;
        if (closedByUsRef.current) return; // unmount / sessionId change — don't reconnect
        // Reconnect with capped exponential backoff; polling covers the gap.
        const delay = Math.min(1000 * 2 ** attemptsRef.current, MAX_BACKOFF_MS);
        attemptsRef.current += 1;
        reconnectRef.current = setTimeout(connect, delay);
      };

      // onerror is followed by onclose; let onclose own the reconnect.
    };

    connect();

    return () => {
      closedByUsRef.current = true;
      clearTimers();
      setConnected(false);
      socketRef.current?.close();
      socketRef.current = null;
    };
  }, [sessionId, queryClient]);

  return { connected, streamingText };
}
