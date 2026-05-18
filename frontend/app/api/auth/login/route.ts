import { NextRequest, NextResponse } from "next/server";
import { persistTokens } from "@/lib/auth/session";

const BACKEND_URL = process.env.BACKEND_INTERNAL_URL ?? "http://backend:8000";

export async function POST(request: NextRequest) {
  // JSON only: a cross-site <form enctype="text/plain"> can post a body that
  // parses as JSON, but cannot set this content type without a CORS
  // preflight — which is what keeps a login CSRF (signing the victim into
  // the attacker's account) out.
  if (!(request.headers.get("content-type") ?? "").toLowerCase().startsWith("application/json")) {
    return NextResponse.json({ detail: "Expected a JSON body.", code: "unsupported_media_type" }, { status: 415 });
  }
  const body = await request.json().catch(() => null);
  if (!body || typeof body !== "object") {
    return NextResponse.json({ detail: "Expected a JSON body.", code: "invalid_body" }, { status: 400 });
  }

  // The browser's address, as Traefik recorded it: the API's per-IP
  // throttles key on it (REST_FRAMEWORK NUM_PROXIES) instead of on this
  // container's address, which every user would share.
  const forwardedFor = request.headers.get("x-forwarded-for");
  const backendResponse = await fetch(`${BACKEND_URL}/api/v1/auth/login/`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(forwardedFor ? { "X-Forwarded-For": forwardedFor } : {}) },
    body: JSON.stringify(body),
    cache: "no-store",
  });

  const data = await backendResponse.json().catch(() => null);

  if (!backendResponse.ok) {
    return NextResponse.json(data ?? { detail: "Login failed.", code: "login_failed" }, {
      status: backendResponse.status,
    });
  }

  await persistTokens({ access: data.access, refresh: data.refresh });
  return new NextResponse(null, { status: 204 });
}
