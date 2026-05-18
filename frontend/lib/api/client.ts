import { getAccessToken, getRefreshToken, persistTokens, refreshTokens } from "@/lib/auth/session";

const BACKEND_URL = process.env.BACKEND_INTERNAL_URL ?? "http://backend:8000";

export class ApiError extends Error {
  status: number;
  code?: string;

  constructor(status: number, detail: string, code?: string) {
    super(detail);
    this.status = status;
    this.code = code;
  }
}

/** Server-side only — call from Server Components, Route Handlers or Server Actions. */
export async function apiFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
  const access = await getAccessToken();
  const response = await doFetch(path, options, access);

  if (response.status !== 401) {
    return parse<T>(response);
  }

  const refresh = await getRefreshToken();
  if (!refresh) throw new ApiError(401, "Not authenticated.", "not_authenticated");

  const tokens = await refreshTokens(refresh);
  if (!tokens) throw new ApiError(401, "Session expired.", "session_expired");

  try {
    await persistTokens(tokens);
  } catch {
    // Cookies can only be written from a Route Handler / Server Action; if we're
    // rendering a Server Component this just means the refresh won't be persisted
    // for the next request — middleware will retry it on the next navigation.
  }

  const retried = await doFetch(path, options, tokens.access);
  return parse<T>(retried);
}

function doFetch(path: string, options: RequestInit, accessToken: string | null) {
  const headers = new Headers(options.headers);
  // FormData bodies (file uploads) need the browser/runtime to set their own
  // multipart Content-Type with boundary — forcing JSON here would corrupt them.
  if (!(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);

  return fetch(`${BACKEND_URL}${path}`, { ...options, headers, cache: "no-store" });
}

async function parse<T>(response: Response): Promise<T> {
  if (response.status === 204) return undefined as T;

  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(response.status, data?.detail ?? "Request failed.", data?.code);
  }
  return data as T;
}

/** Like apiFetch, but for a binary body (e.g. a PDF export). The browser
 * never holds the JWT (BFF pattern), so a plain <a href> can't hit the backend;
 * the server action returns base64 + content-type and the client rebuilds a
 * Blob to download. */
export async function apiFetchBinaryBase64(
  path: string
): Promise<{ base64: string; contentType: string }> {
  const access = await getAccessToken();
  let response = await doFetch(path, {}, access);

  if (response.status === 401) {
    const refresh = await getRefreshToken();
    if (!refresh) throw new ApiError(401, "Not authenticated.", "not_authenticated");
    const tokens = await refreshTokens(refresh);
    if (!tokens) throw new ApiError(401, "Session expired.", "session_expired");
    try {
      await persistTokens(tokens);
    } catch {
      // See apiFetch's identical catch — refresh still succeeded.
    }
    response = await doFetch(path, {}, tokens.access);
  }

  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new ApiError(response.status, data?.detail ?? "Request failed.", data?.code);
  }
  const buffer = await response.arrayBuffer();
  return {
    base64: Buffer.from(buffer).toString("base64"),
    contentType: response.headers.get("content-type") ?? "application/octet-stream",
  };
}

/** Like apiFetch, but for endpoints that return a raw text body (e.g. CSV
 * export) instead of JSON — the browser never holds the JWT (BFF pattern),
 * so a plain <a href> can't hit the backend directly; the caller downloads
 * this text client-side via a Blob instead. */
export async function apiFetchText(path: string, options: RequestInit = {}): Promise<string> {
  const access = await getAccessToken();
  let response = await doFetch(path, options, access);

  if (response.status === 401) {
    const refresh = await getRefreshToken();
    if (!refresh) throw new ApiError(401, "Not authenticated.", "not_authenticated");

    const tokens = await refreshTokens(refresh);
    if (!tokens) throw new ApiError(401, "Session expired.", "session_expired");

    try {
      await persistTokens(tokens);
    } catch {
      // See apiFetch's identical catch above — refresh still succeeded.
    }

    response = await doFetch(path, options, tokens.access);
  }

  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new ApiError(response.status, data?.detail ?? "Request failed.", data?.code);
  }
  return response.text();
}
