import { NextResponse } from "next/server";
import { clearSession, getAccessToken, getRefreshToken } from "@/lib/auth/session";
import { isExpired, refreshTokens } from "@/lib/auth/tokens";

const BACKEND_URL = process.env.BACKEND_INTERNAL_URL ?? "http://backend:8000";

export async function POST() {
  let [access, refresh] = await Promise.all([getAccessToken(), getRefreshToken()]);

  // The access cookie lives 15 minutes, the refresh one 7 days: after a
  // quarter of an hour idle only the refresh token is left, and skipping the
  // backend call then left it valid (not blacklisted) after "logging out".
  // Exchange it first so the backend can revoke the pair it rotates into.
  if (refresh && (!access || isExpired(access))) {
    const rotated = await refreshTokens(refresh).catch(() => null);
    access = rotated?.access ?? null;
    refresh = rotated?.refresh ?? null;
  }

  if (access && refresh) {
    await fetch(`${BACKEND_URL}/api/v1/auth/logout/`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${access}`,
      },
      body: JSON.stringify({ refresh }),
      cache: "no-store",
    }).catch(() => null);
  }

  await clearSession();
  return new NextResponse(null, { status: 204 });
}
