"""Reading an endpoint's records, page by page, up to a cap
(API_DATASOURCES.md).

What comes back is the raw records — JSON objects as the API sent them.
Turning them into tables is the flattener's job (§8, step 4); this module only
knows where the records are in a response and where the next page is.
"""

from dataclasses import dataclass
from urllib.parse import urljoin

from . import limits
from .http import ApiRequestError


@dataclass
class FetchResult:
    records: list
    # True when the pagination ended by itself: every record the endpoint
    # has was read. False when a cap stopped it — the sample the preview
    # banner (§10.3) has to own up to.
    complete: bool
    pages: int
    # What the API says the full set holds, when the endpoint names where to
    # read it (`total_path`, REST only) — None otherwise.
    total: int = None


def get_path(data, dotted):
    """`"data.items"` → data["data"]["items"]; None when any step is missing."""
    for part in dotted.split("."):
        if isinstance(data, dict) and part in data:
            data = data[part]
        else:
            return None
    return data


def _rest_records(body, records_path):
    records = get_path(body, records_path) if records_path else body
    if isinstance(records, list):
        return records
    if not records_path and isinstance(body, dict):
        keys = ", ".join(sorted(k for k, v in body.items() if isinstance(v, list))) or "none"
        raise ApiRequestError(
            f"The response is an object, not a list of records — set the records path (arrays found: {keys})."
        )
    raise ApiRequestError(f"'{records_path}' isn't an array of records in the response.")


def _odata_page(body):
    """(records, next link) for both formats: v4 `{"value": [...],
    "@odata.nextLink": ...}` and v2's verbose `{"d": {"results": [...],
    "__next": ...}}` (or `{"d": [...]}` from a v1-era server)."""
    if isinstance(body, dict) and isinstance(body.get("value"), list):
        return body["value"], body.get("@odata.nextLink")
    wrapped = body.get("d") if isinstance(body, dict) else None
    if isinstance(wrapped, list):
        return wrapped, None
    if isinstance(wrapped, dict) and isinstance(wrapped.get("results"), list):
        return wrapped["results"], wrapped.get("__next")
    raise ApiRequestError("The response isn't an OData collection (no 'value' or 'd.results').")


def fetch_records(client, endpoint, max_records, *, is_odata):
    """Reads `endpoint` until the pagination ends or `max_records` are in
    hand. Never more than `limits.MAX_PAGES` requests, whatever the API says."""
    pagination = endpoint.pagination or {"type": "odata" if is_odata else "none"}
    kind = pagination.get("type", "none")
    params = dict(endpoint.query_params or {})
    headers = {}
    if is_odata:
        # Ask for no more than needed, in pages as large as the server allows
        # — a query_params $top the user set wins. One record more than the
        # cap: a server that stops at $top sends no next link, so the extra
        # record is the only way to know the sample isn't the whole set.
        params.setdefault("$top", max_records + 1)
        headers["Prefer"] = f"odata.maxpagesize={min(max_records + 1, limits.ODATA_MAX_PAGE_SIZE)}"

    page_size = pagination.get("page_size")
    page_number = pagination.get("first_page", 1)
    offset = 0
    if kind == "page":
        params[pagination["page_param"]] = page_number
        if pagination.get("size_param"):
            params[pagination["size_param"]] = page_size
    elif kind == "offset":
        params[pagination["offset_param"]] = offset
        params[pagination["limit_param"]] = page_size

    url = endpoint.path
    records, pages, total = [], 0, None
    while True:
        if pages >= limits.MAX_PAGES:
            return FetchResult(records[:max_records], complete=False, pages=pages, total=total)
        response = client.get(url, params=params, headers=headers)
        pages += 1
        body = response.json()
        if pages == 1 and not is_odata and getattr(endpoint, "total_path", ""):
            announced = get_path(body, endpoint.total_path)
            total = announced if isinstance(announced, int) and not isinstance(announced, bool) else None

        if is_odata:
            batch, next_url = _odata_page(body)
        else:
            batch, next_url = _rest_records(body, endpoint.records_path), None
        records.extend(batch)
        client.stats.records += len(batch)

        has_next = False
        if kind == "odata" or is_odata:
            has_next = bool(next_url)
            if has_next:
                url, params = urljoin(response.url, next_url), {}
        elif kind == "page":
            has_next = bool(batch) and len(batch) >= page_size
            page_number += 1
            params[pagination["page_param"]] = page_number
        elif kind == "offset":
            has_next = bool(batch) and len(batch) >= page_size
            offset += len(batch)
            params[pagination["offset_param"]] = offset
        elif kind == "cursor":
            cursor = get_path(body, pagination["cursor_path"])
            has_next = bool(batch) and cursor not in (None, "")
            params[pagination["cursor_param"]] = cursor
        elif kind == "link_header":
            next_link = (response.links.get("next") or {}).get("url")
            has_next = bool(next_link)
            if has_next:
                url, params = urljoin(response.url, next_link), {}
        elif kind == "next_url":
            next_link = get_path(body, pagination["next_path"])
            has_next = isinstance(next_link, str) and bool(next_link)
            if has_next:
                url, params = urljoin(response.url, next_link), {}

        if not has_next:
            # A last page can still overshoot the cap: then records were left out.
            return FetchResult(records[:max_records], complete=len(records) <= max_records, pages=pages, total=total)
        if len(records) >= max_records:
            return FetchResult(records[:max_records], complete=False, pages=pages, total=total)
