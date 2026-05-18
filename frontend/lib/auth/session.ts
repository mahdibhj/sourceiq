import { cookies } from "next/headers";
import { ACCESS_COOKIE, applyAuthCookies, clearAuthCookies, REFRESH_COOKIE, type TokenPair } from "./tokens";

export type { TokenPair } from "./tokens";
export { isExpired, refreshTokens } from "./tokens";

/** Server Component / Route Handler / Server Action only — reads the current request's cookies. */
export async function getAccessToken(): Promise<string | null> {
  const jar = await cookies();
  return jar.get(ACCESS_COOKIE)?.value ?? null;
}

export async function getRefreshToken(): Promise<string | null> {
  const jar = await cookies();
  return jar.get(REFRESH_COOKIE)?.value ?? null;
}

/** Route Handler / Server Action only — cookies() is write-able in those contexts. */
export async function persistTokens(tokens: TokenPair) {
  const jar = await cookies();
  applyAuthCookies(jar, tokens);
}

export async function clearSession() {
  const jar = await cookies();
  clearAuthCookies(jar);
}
