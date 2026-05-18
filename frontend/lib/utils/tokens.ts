// Rough LLM token estimation for the Prompt Builder's token/cost meter
// Deliberately a heuristic — no
// heavy tokenizer dependency in the bundle: ~4 characters per token is the
// widely-used rule of thumb for English + JSON. It's an *estimate*, always
// labelled as such, meant to flag a prompt that's getting large (the real
// risk: e.g. a decision node fed ~53k tokens of catalog), not to bill.

export function estimateTokens(text: string): number {
  if (!text) return 0;
  return Math.ceil(text.length / 4);
}

// A prompt above this is flagged as "large" — big prompts both cost more and,
// past a point, make the model follow structured instructions less reliably.
export const TOKEN_WARNING_THRESHOLD = 8000;

// Compact human display: 1240 -> "1,240", 53210 -> "53.2k".
export function formatTokenCount(tokens: number): string {
  if (tokens < 1000) return String(tokens);
  return `${(tokens / 1000).toFixed(1)}k`;
}
