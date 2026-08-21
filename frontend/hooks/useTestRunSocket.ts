import { useEffect, useRef, useState } from "react";

// Studio Test Run realtime socket.
// Opens the same per-session WebSocket the chat uses (agents_realtime), but
// surfaces the *raw* run events the canvas needs: which node is running /
// done / failed (to illuminate the graph live), the run id (to fetch the trace
// on completion), and the overall run status.
//
// Same origin-relative URL + cookie-auth as useSessionSocket — behind Traefik
// the httpOnly access_token rides the handshake. `sessionId` is null until a
// test run has been started; the socket only opens for a real session.

export type NodeRunState = "running" | "completed" | "failed";
export type RunStatus = "running" | "completed" | "failed";

function sessionSocketUrl(sessionId: number): string | null {
  if (typeof window === "undefined") return null;
  const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${window.location.host}/ws/agents-workspace/sessions/${sessionId}/`;
}

export function useTestRunSocket(sessionId: number | null, runNonce: number) {
  const [nodeStates, setNodeStates] = useState<Record<string, NodeRunState>>({});
  const [runId, setRunId] = useState<number | null>(null);
  const [runStatus, setRunStatus] = useState<RunStatus | null>(null);
  const socketRef = useRef<WebSocket | null>(null);

  // `runNonce` bumps on each new test run so a fresh run resets the board even
  // on the same session.
  useEffect(() => {
    setNodeStates({});
    setRunId(null);
    setRunStatus(null);
  }, [runNonce]);

  useEffect(() => {
    if (sessionId === null) return;
    const url = sessionSocketUrl(sessionId);
    if (url === null) return;

    const socket = new WebSocket(url);
    socketRef.current = socket;
    const ping = setInterval(() => {
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "ping" }));
    }, 25_000);

    socket.onmessage = (event) => {
      let data: { type?: string; node_label?: string; status?: string; run_id?: number };
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      if (data.run_id !== undefined) setRunId(data.run_id);
      switch (data.type) {
        case "run_started":
          setRunStatus("running");
          setNodeStates({});
          break;
        case "node_started":
          if (data.node_label) setNodeStates((s) => ({ ...s, [data.node_label as string]: "running" }));
          break;
        case "node_finished":
          if (data.node_label) {
            const state: NodeRunState = data.status === "failed" ? "failed" : "completed";
            setNodeStates((s) => ({ ...s, [data.node_label as string]: state }));
          }
          break;
        case "run_completed":
          setRunStatus("completed");
          break;
        case "run_failed":
          setRunStatus("failed");
          break;
        default:
          break;
      }
    };

    return () => {
      clearInterval(ping);
      socket.close();
      socketRef.current = null;
    };
  }, [sessionId, runNonce]);

  return { nodeStates, runId, runStatus };
}
