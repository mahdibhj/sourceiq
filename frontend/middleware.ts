import { NextRequest, NextResponse } from "next/server";
import { ACCESS_COOKIE, REFRESH_COOKIE, applyAuthCookies, isExpired, refreshTokens } from "@/lib/auth/tokens";

const PUBLIC_PATHS = ["/login", "/register"];

export async function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  if (PUBLIC_PATHS.some((path) => pathname === path || pathname.startsWith(`${path}/`))) {
    return NextResponse.next();
  }

  const access = request.cookies.get(ACCESS_COOKIE)?.value;
  if (access && !isExpired(access)) {
    return NextResponse.next();
  }

  const refresh = request.cookies.get(REFRESH_COOKIE)?.value;
  if (refresh) {
    const tokens = await refreshTokens(refresh);
    if (tokens) {
      const response = NextResponse.next();
      applyAuthCookies(response.cookies, tokens);
      return response;
    }
  }

  const loginUrl = new URL("/login", request.url);
  loginUrl.searchParams.set("next", pathname);
  return NextResponse.redirect(loginUrl);
}

export const config = {
  // Excludes static asset files (svg/png/... served from /public) in addition
  // to the framework's own paths — without this, a public-page image request
  // (e.g. the login page's own logo) has no auth cookie yet and gets bounced
  // through this same redirect, which is exactly the bug that surfaced when
  // the login page started rendering /sourceiq-logo.svg directly.
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)"],
};
