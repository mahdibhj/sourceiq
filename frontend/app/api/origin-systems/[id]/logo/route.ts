import { NextResponse } from "next/server";
import { apiFetchBinaryBase64 } from "@/lib/api/client";

/** Serves an origin system's logo to the browser.
 *
 * Needed because backend media is not browser-reachable here: Traefik sends
 * everything but `/ws` to this Next app, and the API's own absolute media URLs
 * point at `http://backend:8000`, which only the BFF can resolve. An `<img>` tag
 * also can't carry the JWT — it is in an httpOnly cookie this route handler
 * reads server-side, exactly like every other backend byte in this app.
 */
// Route params arrive URL-decoded: without this check `..%2F…%3F` in `id`
// rewrote the backend path, turning this route into a same-origin proxy for
// any authenticated GET of the API, served with the API's content type.
const NUMERIC_ID = /^[0-9]{1,12}$/;
const IMAGE_TYPES = new Set(["image/png", "image/jpeg", "image/gif", "image/webp"]);

export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!NUMERIC_ID.test(id)) {
    return new NextResponse(null, { status: 404 });
  }
  try {
    const { base64, contentType } = await apiFetchBinaryBase64(`/api/v1/origin-systems/${id}/logo/`);
    const mediaType = (contentType || "").split(";")[0].trim().toLowerCase();
    if (!IMAGE_TYPES.has(mediaType)) {
      return new NextResponse(null, { status: 404 });
    }
    return new NextResponse(Buffer.from(base64, "base64"), {
      headers: {
        "Content-Type": mediaType,
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        // The bytes only change when a super user uploads a new logo, and the
        // URL is per-system — a short cache keeps list screens from re-fetching
        // the same image for every row.
        "Cache-Control": "private, max-age=300",
      },
    });
  } catch {
    return new NextResponse(null, { status: 404 });
  }
}
