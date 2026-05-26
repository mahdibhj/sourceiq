import { NextResponse } from "next/server";
import { ApiError, apiFetchText } from "@/lib/api/client";

/** Downloads an organization's access review as CSV.
 *
 * The browser can't call the API itself: Traefik sends everything but `/ws` to
 * this Next app, and the JWT lives in an httpOnly cookie only the BFF reads.
 * So the "Download CSV" link points here, and this handler forwards the call
 * with the user's token — the backend still decides (`org_audit: view`), this
 * route only relays its answer. Same pattern as the origin-system logo route.
 */
// Route params arrive URL-decoded: anything but a Django slug could rewrite
// the backend path (`..%2F…`) and turn this route into a proxy for any GET.
const ORG_SLUG = /^[-a-zA-Z0-9_]{1,100}$/;

export async function GET(_request: Request, { params }: { params: Promise<{ orgSlug: string }> }) {
  const { orgSlug } = await params;
  if (!ORG_SLUG.test(orgSlug)) {
    return new NextResponse(null, { status: 404 });
  }
  try {
    const csv = await apiFetchText(`/api/v1/organizations/${orgSlug}/access-review/?export=csv`);
    return new NextResponse(csv, {
      headers: {
        "Content-Type": "text/csv; charset=utf-8",
        "Content-Disposition": `attachment; filename="access-review-${orgSlug}.csv"`,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
      },
    });
  } catch (error) {
    const status = error instanceof ApiError ? error.status : 502;
    const message =
      status === 401
        ? "Your session has expired. Sign in again, then retry the download."
        : status === 403
          ? "You don't have permission to export this organization's access review."
          : status === 404
            ? "Organization not found."
            : "The access review could not be exported.";
    return new NextResponse(message, {
      status: status >= 400 && status < 600 ? status : 502,
      headers: { "Content-Type": "text/plain; charset=utf-8", "X-Content-Type-Options": "nosniff" },
    });
  }
}
