"""Format parsers — plain text out of a file object. No AI, no models, no
Django: just parsing, so both `apps.knowledge` (datasource documentation) and
`apps.kpis` (business documents) share one implementation instead of two that
drift apart.

Tables are preserved as markdown rather than flattened into prose — data
dictionaries and KPI definitions are overwhelmingly tabular, and the row/column
structure is most of the meaning. A scanned/image-only PDF fails loudly with an
honest reason instead of silently producing empty text.
"""

import docx
import openpyxl
import pdfplumber
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

# Below this many characters per page, a PDF is treated as scanned/image-only
# (no usable text layer) rather than genuinely sparse-but-real text.
MIN_CHARS_PER_PAGE = 10


class ExtractionFailed(Exception):
    pass


def table_to_markdown(rows):
    lines = []
    for i, row in enumerate(rows):
        cells = [str(cell).strip() if cell is not None else "" for cell in row]
        lines.append("| " + " | ".join(cells) + " |")
        if i == 0:
            lines.append("| " + " | ".join("---" for _ in cells) + " |")
    return "\n".join(lines)


def extract_word(file_obj):
    document = docx.Document(file_obj)
    parts = []
    # Iterate the body's raw children (not document.paragraphs/.tables
    # separately) so a heading stays adjacent to the table it introduces —
    # that ordering is itself a signal worth preserving for the AI extractor.
    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            if not text:
                continue
            style = (paragraph.style.name or "").lower()
            if "heading 1" in style or style == "title":
                parts.append(f"# {text}")
            elif "heading 2" in style:
                parts.append(f"## {text}")
            elif "heading" in style:
                parts.append(f"### {text}")
            else:
                parts.append(text)
        elif isinstance(child, CT_Tbl):
            table = Table(child, document)
            rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
            if rows:
                parts.append(table_to_markdown(rows))
    return "\n\n".join(parts)


PAGE_MARKER_PREFIX = "<!-- page "


def extract_pdf(file_obj, page_markers=False):
    """`page_markers=True` interleaves a `<!-- page N -->` comment before each
    page's text, which is what lets sectioning report an honest `page_ref`
    later — without it a citation can only say "somewhere in this PDF". Off by
    default so callers that just want the prose (kpis) get exactly that."""
    parts = []
    total_chars = 0
    with pdfplumber.open(file_obj) as pdf:
        page_count = len(pdf.pages)
        for number, page in enumerate(pdf.pages, start=1):
            text = (page.extract_text() or "").strip()
            total_chars += len(text)
            if text:
                parts.append(f"{PAGE_MARKER_PREFIX}{number} -->\n{text}" if page_markers else text)
            for table in page.extract_tables():
                rows = [row for row in table if row]
                if rows:
                    parts.append(table_to_markdown(rows))

    if page_count > 0 and total_chars < MIN_CHARS_PER_PAGE * page_count:
        raise ExtractionFailed(
            "This PDF appears to be scanned/image-based — no extractable text found. "
            "OCR isn't supported yet."
        )
    return "\n\n".join(parts)


def extract_excel(file_obj):
    workbook = openpyxl.load_workbook(file_obj, data_only=True)
    parts = []
    for sheet in workbook.worksheets:
        rows = [list(row) for row in sheet.iter_rows(values_only=True)]
        rows = [row for row in rows if any(cell is not None and str(cell).strip() for cell in row)]
        if not rows:
            continue
        parts.append(f"## {sheet.title}")
        parts.append(table_to_markdown(rows))
    return "\n\n".join(parts)


def extract_plain_text(file_obj):
    raw = file_obj.read()
    if isinstance(raw, bytes):
        # utf-8 first, then latin-1 as a never-fails fallback — a data
        # dictionary exported from an old Windows tool is a realistic input,
        # and mangled accents beat a hard failure.
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("latin-1", errors="replace")
    return raw


_BLOCK_TAGS_TO_STRIP = ("script", "style", "nav", "footer", "header", "aside", "noscript", "form")


def extract_html(html):
    """HTML string -> markdown-ish text. Headings become #/##/### so the
    sectioning pass has the same structural signal it gets from Word."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(list(_BLOCK_TAGS_TO_STRIP)):
        tag.decompose()

    # Prefer the semantic content container when the page offers one — it's
    # what keeps a wiki page's actual body from being buried in chrome.
    root = soup.find("main") or soup.find("article") or soup.body or soup

    parts = []
    for element in root.find_all(["h1", "h2", "h3", "h4", "p", "li", "pre", "table"]):
        if element.name == "table":
            rows = []
            for tr in element.find_all("tr"):
                cells = [cell.get_text(" ", strip=True) for cell in tr.find_all(["th", "td"])]
                if cells:
                    rows.append(cells)
            if rows:
                parts.append(table_to_markdown(rows))
            continue

        text = element.get_text(" ", strip=True)
        if not text:
            continue
        if element.name == "h1":
            parts.append(f"# {text}")
        elif element.name == "h2":
            parts.append(f"## {text}")
        elif element.name in ("h3", "h4"):
            parts.append(f"### {text}")
        elif element.name == "li":
            parts.append(f"- {text}")
        else:
            parts.append(text)

    if not parts:
        raise ExtractionFailed(
            "No readable text found on this page. Pages that render their content with "
            "JavaScript can't be read server-side — save the page as PDF and upload it instead."
        )
    return "\n\n".join(parts)


def html_title(html):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    if soup.title and soup.title.string:
        return soup.title.string.strip()[:255]
    return ""
