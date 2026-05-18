const BACKEND_URL = process.env.BACKEND_INTERNAL_URL ?? "http://backend:8000";
const COOKIE_SECURE = process.env.COOKIE_SECURE === "true";

export const ACCESS_COOKIE = "access_token";
export const REFRESH_COOKIE = "refresh_token";

const ACCESS_MAX_AGE = 60 * 15; // 15 minutes, mirrors SIMPLE_JWT.ACCESS_TOKEN_LIFETIME
const REFRESH_MAX_AGE = 60 * 60 * 24 * 7; // 7 days, mirrors SIMPLE_JWT.REFRESH_TOKEN_LIFETIME

const cookieOptions = {
  httpOnly: true,
  secure: COOKIE_SECURE,
  sameSite: "lax" as const,
  path: "/",
};

export type TokenPair = { access: string; refresh: string };

type CookieJar = {
  set: (name: string, value: string, options?: Record<string, unknown>) => void;
};

/** Safe for both Edge Middleware (NextResponse.cookies) and Node (next/headers cookies()). */
export function applyAuthCookies(jar: CookieJar, tokens: TokenPair) {
  jar.set(ACCESS_COOKIE, tokens.access, { ...cookieOptions, maxAge: ACCESS_MAX_AGE });
  jar.set(REFRESH_COOKIE, tokens.refresh, { ...cookieOptions, maxAge: REFRESH_MAX_AGE });
}

export function clearAuthCookies(jar: CookieJar) {
  jar.set(ACCESS_COOKIE, "", { ...cookieOptions, maxAge: 0 });
  jar.set(REFRESH_COOKIE, "", { ...cookieOptions, maxAge: 0 });
}

export function isExpired(accessToken: string, bufferSeconds = 10): boolean {
  try {
    const payload = accessToken.split(".")[1];
    const decoded = JSON.parse(atob(payload));
    return Date.now() / 1000 >= decoded.exp - bufferSeconds;
  } catch {
    return true;
  }
}

export async function refreshTokens(refresh: string): Promise<TokenPair | null> {
  const response = await fetch(`${BACKEND_URL}/api/v1/auth/refresh/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh }),
    cache: "no-store",
  });
  if (!response.ok) return null;
  const data = await response.json();
  return { access: data.access, refresh: data.refresh ?? refresh };
}
