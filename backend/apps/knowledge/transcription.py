"""Turning an uploaded image (an ERD screenshot, a photographed data
dictionary) into markdown text, so it can go through exactly the same
sectioning + analysis pipeline as every other format.

This is the one ingestion step that costs an LLM call. It's deliberately a
*transcription*, not an interpretation: the model is asked to write down what
it can read, not to explain what it thinks the schema means. Interpretation is
the Document Analyst's job, one step later, working from text like it does for
every other document — one place where meaning is extracted, not two.
"""

import base64
import io
import mimetypes

from apps.llm.client import SUPPORTED_IMAGE_MEDIA_TYPES, LLMError, generate_structured  # noqa: I001

from .parsers import ExtractionFailed

# Providers cap the payload of a single image (Anthropic's is ~5 MB base64).
# Downscale before we get anywhere near it — a 4000px-wide screenshot carries
# no more readable text than a 1600px one, it just costs more.
MAX_DIMENSION = 1600
JPEG_QUALITY = 85

_PROMPT = """You are transcribing an image that is part of a database's documentation.

Write down everything readable in the image, as markdown:
- Tables (entity/attribute grids, data dictionaries) become markdown tables, preserving the header row.
- Diagram boxes (an ERD, a schema drawing) become a heading per box, with its listed columns as a bullet list underneath.
- Arrows/links between boxes become lines of the form `A.column -> B.column` under a "Relationships" heading.
- Free text (notes, legends, annotations) is transcribed as-is.

Rules:
- Transcribe only what is actually legible. Never invent a table, column, or relationship to make the result look complete.
- If part of the image is unreadable, write `[unreadable]` at that point rather than guessing.
- Do not explain or interpret the content. Transcribe it.

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{
  "markdown": "<the transcription>",
  "language": "<ISO 639-1 code of the language used in the image, e.g. fr or en>",
  "is_legible": <true if you could read anything meaningful at all, false otherwise>
}"""


def guess_media_type(filename):
    media_type, _ = mimetypes.guess_type(filename or "")
    if media_type in SUPPORTED_IMAGE_MEDIA_TYPES:
        return media_type
    return None


def prepare_image(raw_bytes, media_type):
    """Downscale if needed and return (media_type, base64 string)."""
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(raw_bytes))
        image.load()
    except Exception as exc:
        raise ExtractionFailed(f"This file could not be read as an image: {exc}") from exc

    if max(image.size) <= MAX_DIMENSION:
        return media_type, base64.b64encode(raw_bytes).decode("ascii")

    image.thumbnail((MAX_DIMENSION, MAX_DIMENSION))
    buffer = io.BytesIO()
    if image.mode in ("RGBA", "P", "LA"):
        image = image.convert("RGB")
    image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    return "image/jpeg", base64.b64encode(buffer.getvalue()).decode("ascii")


def transcribe_image(document, provider=None, triggered_by=None):
    """Returns (markdown, language). Raises ExtractionFailed with a reason a
    human can act on."""
    media_type = guess_media_type(document.file.name)
    if not media_type:
        raise ExtractionFailed(
            f"Unsupported image format. Supported: {', '.join(t.split('/')[1] for t in SUPPORTED_IMAGE_MEDIA_TYPES)}."
        )

    with document.file.open("rb") as f:
        raw = f.read()
    media_type, encoded = prepare_image(raw, media_type)

    try:
        result = generate_structured(
            project=document.datasource.project,
            task_name="transcribe_document_image",
            prompt=_PROMPT,
            provider=provider,
            temperature=0.0,
            scope_type="ds_document",
            scope_id=document.id,
            triggered_by=triggered_by,
            images=[{"media_type": media_type, "data": encoded}],
        )
    except LLMError as exc:
        # A model without vision fails here. Say so in terms the user can act
        # on rather than surfacing a raw SDK error.
        raise ExtractionFailed(
            f"Image transcription failed: {exc}. Check that this project's LLM provider "
            "is configured with a vision-capable model."
        ) from exc

    markdown = (result.get("markdown") or "").strip()
    if not result.get("is_legible") or not markdown:
        raise ExtractionFailed("Nothing legible could be read from this image.")
    return markdown, (result.get("language") or "")[:10]
