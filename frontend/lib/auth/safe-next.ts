/**
 * The post-login destination, reduced to a same-origin path.
 *
 * `?next=` comes from the URL, so anyone can write it. Handed to
 * `router.push` unchecked it was an open redirect (`//evil.example`,
 * `/\evil.example`, `https://evil.example`) and, with a `javascript:` value,
 * script execution in the app's origin right after the victim signed in.
 * Only a path starting with a single `/` is kept; anything else becomes `/`.
 */
export function safeNextPath(value: unknown): string {
  if (typeof value !== "string" || value.length === 0 || value.length > 2048) return "/";
  if (!value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return "/";
  // Control characters and backslashes are rewritten or dropped by URL
  // parsers (`/\t/evil.example` → `//evil.example`): refuse them outright.
  if (/[\u0000-\u001f\u007f\\]/.test(value)) return "/";
  try {
    const base = "https://sourceiq.invalid";
    const parsed = new URL(value, base);
    if (parsed.origin !== base) return "/";
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return "/";
  }
}
