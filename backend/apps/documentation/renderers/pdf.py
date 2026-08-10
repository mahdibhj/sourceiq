"""PDF renderer (spec §6): the snapshot HTML -> PDF via WeasyPrint.

WeasyPrint understands @page, headers/footers, page numbering and internal
anchors, so what the user sees on screen is the PDF, and the TOC is clickable
for free. It needs system libraries (Pango/Cairo/GDK-PixBuf) — installed in the
backend Docker image. If they're absent the renderer fails with an explicit
message, never silently (spec §10 #1).
"""


# WeasyPrint's default fetcher follows `http(s)://` and `file://` URLs found
# anywhere in the HTML or CSS — from the worker, inside the platform's
# network. The document embeds nothing external (no image, font or stylesheet
# URL), so only inline `data:` URLs are let through.
ALLOWED_PROTOCOLS = frozenset({"data"})


def render_pdf(html: str) -> bytes:
    try:
        from weasyprint import HTML
    except (ImportError, OSError) as exc:  # pragma: no cover - depends on system libs
        raise RuntimeError(
            "PDF export requires WeasyPrint and its system libraries "
            "(Pango/Cairo/GDK-PixBuf). Run the backend in Docker, where they are installed."
        ) from exc
    from weasyprint import URLFetcher

    fetcher = URLFetcher(allowed_protocols=ALLOWED_PROTOCOLS, allow_redirects=False)
    return HTML(string=html, url_fetcher=fetcher).write_pdf()
