"""Finding an API's endpoints, and trying one before saving it
(API_DATASOURCES.md).

Discovery only ever *proposes*: nothing here creates an endpoint. The user
ticks what to keep, and `bulk-create` saves it through the same serializer as a
hand-made endpoint — so a proposal can't smuggle in a configuration a person
couldn't have typed.

An OpenAPI document only proposes endpoints. Column types always come from
real records (§6.2): a spec is often behind the API it describes.
"""

import json
from urllib.parse import urlsplit

import yaml

from ..models import ApiConnection, ApiEndpoint
from . import odata
from .fetch import fetch_records, get_path
from .flatten import infer_schema, unique_name
from .http import ApiClient, ApiRequestError, origin_of

TRY_RECORDS = 20
RAW_PREVIEW_CHARS = 20_000

# Where a list of records usually sits in an object response, most likely first.
_RECORD_KEYS = ("data", "items", "results", "value", "records", "content", "entries", "rows")
_PAGE_PARAMS = ("page", "pageNumber", "page_number", "pageNo")
_SIZE_PARAMS = ("per_page", "perPage", "page_size", "pageSize", "size", "limit")
_OFFSET_PARAMS = ("offset", "skip", "start", "$skip")
_LIMIT_PARAMS = ("limit", "take", "top", "$top", "count", "size", "page_size", "pageSize")
_CURSOR_PARAMS = ("cursor", "after", "page_token", "pageToken", "next_token", "nextToken", "continuation", "starting_after")
_CURSOR_FIELDS = ("next_cursor", "nextCursor", "cursor", "next_page_token", "nextPageToken", "next_token", "nextToken")
_NEXT_URL_FIELDS = ("next", "next_url", "nextUrl", "nextLink", "@odata.nextLink")
DEFAULT_PAGE_SIZE = 100


# --- OData ----------------------------------------------------------------------


def discover_odata(connector):
    """One proposal per entity set in $metadata. Dataverse declares
    thousands: they all come back, and the dialog filters (§7.1)."""
    with connector.client() as client:
        metadata = odata.parse_metadata(client.get("$metadata", headers={"Accept": "application/xml"}).text)

    existing = {e.path.strip("/"): e.name for e in ApiEndpoint.objects.filter(datasource=connector.datasource)}
    taken = {name: ("existing", path) for path, name in existing.items()}
    group = unique_name([metadata.container_name], {}, ()) if metadata.container_name else "odata"

    proposals = []
    for set_name, entity_type in sorted(metadata.entity_sets.items()):
        if entity_type not in metadata.entity_types:
            continue
        properties, key = metadata.resolve(entity_type, metadata.entity_types)
        proposals.append(
            {
                "name": existing.get(set_name) or unique_name([set_name], taken, ("set", set_name)),
                "group": group,
                "path": set_name,
                "pagination": {"type": "odata"},
                "primary_key": key,
                "odata_entity_type": entity_type,
                "source": ApiEndpoint.Source.ODATA_METADATA,
                "summary": f"{entity_type.rsplit('.', 1)[-1]} · {len(properties)} properties",
                "already_exists": set_name in existing,
            }
        )
    return {"proposals": proposals, "warnings": []}


# --- OpenAPI --------------------------------------------------------------------


class _NoAliasLoader(yaml.SafeLoader):
    """YAML aliases are how a small document expands into an enormous one
    (the YAML "billion laughs"). An OpenAPI spec has no use for them."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("YAML aliases aren't accepted in an OpenAPI document.")
        return super().compose_node(parent, index)


def load_spec(text):
    try:
        spec = json.loads(text)
    except ValueError:
        try:
            spec = yaml.load(text, Loader=_NoAliasLoader)  # noqa: S506 — a SafeLoader subclass
        except yaml.YAMLError as exc:
            raise ApiRequestError("The document is neither valid JSON nor valid YAML.") from exc
    if not isinstance(spec, dict):
        raise ApiRequestError("The document isn't an OpenAPI description.")
    if "swagger" in spec:
        raise ApiRequestError("This is a Swagger 2 document — only OpenAPI 3 is supported.")
    if not str(spec.get("openapi", "")).startswith("3"):
        raise ApiRequestError("The document isn't an OpenAPI 3 description.")
    return spec


def fetch_spec(connector, url):
    """A spec is often served by the API itself, so a relative path or a URL
    on the API's origin is fetched with the datasource's authentication. A
    spec elsewhere is fetched bare — through the same guarded client."""
    same_origin = "://" not in url or origin_of(url) == origin_of(connector.datasource.api_connection.base_url)
    if same_origin:
        client = connector.client()
    else:
        parts = urlsplit(url)
        client = ApiClient(ApiConnection(base_url=f"{parts.scheme}://{parts.netloc}", auth_type="none"))
    with client:
        return client.get(url, headers={"Accept": "application/json, application/yaml;q=0.9, */*;q=0.8"}).text


def discover_openapi(connector, *, url=None, document=None):
    if document is None and not url:
        raise ApiRequestError("Give the OpenAPI document's URL, or upload the file.")
    spec = load_spec(document if document is not None else fetch_spec(connector, url))

    warnings = []
    prefix = _server_prefix(spec, connector.datasource.api_connection.base_url, warnings)
    existing = {e.path: e.name for e in ApiEndpoint.objects.filter(datasource=connector.datasource)}
    taken = {name: ("existing", path) for path, name in existing.items()}
    skipped_parameters = skipped_shape = 0

    proposals = []
    for raw_path, item in (spec.get("paths") or {}).items():
        operation = (item or {}).get("get") if isinstance(item, dict) else None
        if not isinstance(operation, dict):
            continue
        if "{" in raw_path:
            skipped_parameters += 1
            continue
        schema = _response_schema(spec, operation)
        records_path = _records_path(spec, schema) if schema is not None else None
        if records_path is None:
            skipped_shape += 1
            continue

        path = prefix + raw_path
        parameters = [_resolve(spec, p) for p in (item.get("parameters") or []) + (operation.get("parameters") or [])]
        query = [p.get("name") for p in parameters if isinstance(p, dict) and p.get("in") == "query" and p.get("name")]
        pagination, note = _guess_pagination(spec, operation, query, schema)
        segments = [s for s in raw_path.split("/") if s] or ["root"]
        proposals.append(
            {
                "name": existing.get(path) or unique_name(segments[-1:], taken, ("path", path)),
                "group": "api",
                "path": path,
                "records_path": records_path,
                "pagination": pagination,
                "source": ApiEndpoint.Source.OPENAPI,
                "summary": operation.get("summary") or operation.get("operationId") or "",
                "note": note,
                "already_exists": path in existing,
            }
        )

    if skipped_parameters:
        warnings.append(f"{skipped_parameters} GET endpoint(s) with path parameters were skipped (not supported yet).")
    if skipped_shape:
        warnings.append(f"{skipped_shape} GET endpoint(s) don't answer a list of records and were skipped.")
    return {"proposals": proposals, "warnings": warnings}


def _server_prefix(spec, base_url, warnings):
    """Spec paths are relative to `servers[0]`. If that server's path goes
    deeper than the datasource's base URL, the difference is prefixed to every
    proposed path; if they disagree otherwise, the user is told."""
    servers = spec.get("servers") or []
    server_url = servers[0].get("url", "") if servers and isinstance(servers[0], dict) else ""
    server_path = urlsplit(server_url).path.rstrip("/")
    base_path = urlsplit(base_url).path.rstrip("/")
    if not server_path or server_path == base_path:
        return ""
    if server_path.startswith(base_path + "/") or not base_path:
        return server_path[len(base_path):]
    warnings.append(
        f"The document's server path ({server_path}) doesn't match the datasource's base URL path ({base_path}) — "
        "check the proposed paths."
    )
    return ""


def _resolve(spec, node, depth=0):
    """Follows local `$ref`s ("#/components/…"); an external one resolves to
    nothing rather than being fetched."""
    while isinstance(node, dict) and "$ref" in node and depth < 20:
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            return None
        node = spec
        for part in ref[2:].split("/"):
            node = node.get(part.replace("~1", "/").replace("~0", "~")) if isinstance(node, dict) else None
        depth += 1
    return node


def _properties(spec, schema):
    schema = _resolve(spec, schema) or {}
    properties = dict(schema.get("properties") or {})
    for part in schema.get("allOf") or []:
        properties.update(_properties(spec, part))
    for key in ("oneOf", "anyOf"):
        if schema.get(key):
            properties.update(_properties(spec, schema[key][0]))
    return properties


def _is_array(spec, schema):
    schema = _resolve(spec, schema) or {}
    return schema.get("type") == "array" or "items" in schema


def _response_schema(spec, operation):
    responses = operation.get("responses") or {}
    response = next((responses[c] for c in ("200", 200, "2XX", "default") if c in responses), None)
    content = (_resolve(spec, response) or {}).get("content") or {}
    for media_type, body in content.items():
        if "json" in media_type and isinstance(body, dict) and "schema" in body:
            return body["schema"]
    return None


def _records_path(spec, schema):
    """"" for an array response, "data" or "data.items" for an object holding
    one, None when the response isn't a list of records at all."""
    if _is_array(spec, schema):
        return ""
    properties = _properties(spec, schema)
    arrays = [name for name, prop in properties.items() if _is_array(spec, prop)]
    if arrays:
        return next((key for key in _RECORD_KEYS if key in arrays), arrays[0])
    for name, prop in properties.items():
        inner = [n for n, p in _properties(spec, prop).items() if _is_array(spec, p)]
        if inner:
            return f"{name}.{next((key for key in _RECORD_KEYS if key in inner), inner[0])}"
    return None


def _first(candidates, available):
    return next((c for c in candidates if c in available), None)


def _guess_pagination(spec, operation, query, schema):
    """A guess from parameter and field names, never more: the proposal says
    which rule it used, and the user checks it with "Try" (§6.1)."""
    response_fields = set(_properties(spec, schema))
    cursor_param = _first(_CURSOR_PARAMS, query)
    cursor_field = _first(_CURSOR_FIELDS, response_fields)
    next_field = _first(_NEXT_URL_FIELDS, response_fields)
    headers = ((operation.get("responses") or {}).get("200") or {}).get("headers") or {}

    if cursor_param and cursor_field:
        return {"type": "cursor", "cursor_param": cursor_param, "cursor_path": cursor_field}, f"cursor: {cursor_param} ← {cursor_field}"
    if any(h.lower() == "link" for h in headers):
        return {"type": "link_header"}, "Link header"
    if next_field:
        return {"type": "next_url", "next_path": next_field}, f"next URL in '{next_field}'"
    offset_param, limit_param = _first(_OFFSET_PARAMS, query), _first(_LIMIT_PARAMS, query)
    if offset_param and limit_param:
        return (
            {"type": "offset", "offset_param": offset_param, "limit_param": limit_param, "page_size": DEFAULT_PAGE_SIZE},
            f"offset: {offset_param} / {limit_param}",
        )
    page_param = _first(_PAGE_PARAMS, query)
    if page_param:
        pagination = {"type": "page", "page_param": page_param, "page_size": DEFAULT_PAGE_SIZE}
        size_param = _first(_SIZE_PARAMS, query)
        if size_param:
            pagination["size_param"] = size_param
        return pagination, f"page number: {page_param}"
    if cursor_param:
        return {"type": "none"}, (
            f"A '{cursor_param}' parameter suggests cursor pagination, but where the response gives the next "
            "cursor isn't documented — set it by hand."
        )
    return {"type": "none"}, ""


# --- Try ------------------------------------------------------------------------


class _FirstResponse:
    """Wraps a client to keep the first response `fetch_records` receives —
    the raw page the Try panel shows."""

    def __init__(self, client):
        self.client = client
        self.stats = client.stats
        self.first = None

    def get(self, *args, **kwargs):
        response = self.client.get(*args, **kwargs)
        if self.first is None:
            self.first = response
        return response


def detect_records_path(body):
    """The first array of objects in a response, at most two levels down."""
    if isinstance(body, list):
        return ""
    if not isinstance(body, dict):
        return None
    arrays = [k for k, v in body.items() if isinstance(v, list)]
    if arrays:
        return next((k for k in _RECORD_KEYS if k in arrays), arrays[0])
    for key, value in body.items():
        if isinstance(value, dict):
            inner = [k for k, v in value.items() if isinstance(v, list)]
            if inner:
                return f"{key}.{next((k for k in _RECORD_KEYS if k in inner), inner[0])}"
    return None


def try_endpoint(connector, endpoint):
    """Reads the first records of an unsaved endpoint configuration and
    shows what they would become (§6.1). Nothing is persisted. The answer
    carries real values: it goes to the user's screen, never to a model."""
    detected = None
    with connector.client() as client:
        recorder = _FirstResponse(client)
        try:
            result = fetch_records(recorder, endpoint, TRY_RECORDS, is_odata=connector.is_odata)
        except ApiRequestError:
            # An object answer without a records path is the common first
            # mistake: find the array ourselves and say where it was.
            first = recorder.first
            detected = detect_records_path(first.json()) if first is not None and not endpoint.records_path else None
            if not detected or connector.is_odata:
                raise
            endpoint.records_path = detected
            recorder = _FirstResponse(client)
            result = fetch_records(recorder, endpoint, TRY_RECORDS, is_odata=connector.is_odata)
        first = recorder.first
        stats = client.stats.as_dict()

    schema = infer_schema(result.records, name=endpoint.name or "preview", primary_key=endpoint.primary_key or ())
    return {
        "records": result.records,
        "raw": first.text[:RAW_PREVIEW_CHARS],
        "raw_truncated": len(first.text) > RAW_PREVIEW_CHARS,
        "detected_records_path": detected,
        "tables": [
            {
                "name": table.name,
                "json_path": ".".join(table.json_path),
                "columns": [
                    {
                        "name": c.name,
                        "data_type": c.data_type,
                        "nullable": c.nullable,
                        "is_primary_key": c.is_primary_key,
                        "path": ".".join(c.path) if c.path is not None else None,
                    }
                    for c in table.columns
                ],
            }
            for table in schema.walk()
        ],
        "pagination": {
            "pages_read": result.pages,
            "complete": result.complete,
            "hints": _pagination_hints(endpoint, first, connector.is_odata),
        },
        "stats": stats,
    }


def _pagination_hints(endpoint, first, is_odata):
    """What the first page suggests, when the configuration doesn't follow it."""
    kind = (endpoint.pagination or {}).get("type", "none")
    if is_odata or kind != "none":
        return []
    hints = []
    if first.links.get("next"):
        hints.append("The response has a Link header with rel=\"next\" — try link_header pagination.")
    try:
        body = first.json()
    except ApiRequestError:
        return hints
    if isinstance(body, dict):
        for field in _NEXT_URL_FIELDS:
            if isinstance(get_path(body, field), str):
                hints.append(f"The response has a '{field}' URL — try next_url pagination with next_path '{field}'.")
        for field in _CURSOR_FIELDS:
            if get_path(body, field) not in (None, ""):
                hints.append(f"The response has a '{field}' value — try cursor pagination with cursor_path '{field}'.")
    return hints

