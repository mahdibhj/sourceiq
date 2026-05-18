import { NextResponse } from "next/server";
import { clearSession, getRefreshToken, persistTokens, refreshTokens } from "@/lib/auth/session";

export async function POST() {
  const refresh = await getRefreshToken();
  if (!refresh) {
    return NextResponse.json({ detail: "Not authenticated.", code: "not_authenticated" }, { status: 401 });
  }

  const tokens = await refreshTokens(refresh);
  if (!tokens) {
    await clearSession();
    return NextResponse.json({ detail: "Session expired.", code: "session_expired" }, { status: 401 });
  }

  await persistTokens(tokens);
  return new NextResponse(null, { status: 204 });
}
