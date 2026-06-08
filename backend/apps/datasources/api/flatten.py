"""JSON records → relational tables (API_DATASOURCES.md).

Two halves, one set of rules:

- `infer_schema` reads a sample and decides the tables and columns — names,
  types, which nested arrays become child tables. Introspection (step 5)
  writes its result to the catalog, and each table's `layout` (column name →
  JSON path) to its `ApiTableBinding`.
- `extract_rows` does the reverse at preview/profiling time: given the stored
  layouts, it pulls each row's values out of fresh records. It never re-derives
  a name, so a preview produces exactly the columns the catalog describes —
  whatever the new sample looks like.

The names are stable on purpose: a query written against these tables in SQL
Intelligence, or a lineage drawn from it, keeps meaning the same thing across
re-introspections.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field

from .http import ApiRequestError

# Nested objects expand into columns, nested arrays of objects into child
# tables, down to this depth; beyond it the value stays one `json` column.
MAX_DEPTH = 3
MAX_NAME_LENGTH = 63
SEPARATOR = "__"

ROW_KEY = "_row_key"
PARENT_ROW_KEY = "_parent_row_key"
LIST_INDEX = "_list_idx"
TECHNICAL_COLUMNS = (ROW_KEY, PARENT_ROW_KEY, LIST_INDEX)

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")
_SCALAR_KINDS = frozenset({"int", "float", "bool", "date", "timestamp", "str"})


# --- names -------------------------------------------------------------------


def normalize_segment(key):
    """One JSON key → snake_case `[a-z0-9_]`: `DocEntry` → `doc_entry`,
    `@odata.etag` → `odata_etag`."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(key))
    text = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", text)
    text = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return text or "field"


def _short_hash(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def _fit(name, identity):
    return f"{name[: MAX_NAME_LENGTH - 9]}_{_short_hash(json.dumps(list(identity), default=str))}"


def child_table_name(parent_name, path):
    """`orders` + ("lines",) → `orders__lines`. The parent's name is already
    normalized and kept as is — normalizing it again would fold its own
    `__` into `_`."""
    name = parent_name + SEPARATOR + SEPARATOR.join(normalize_segment(s) for s in path)
    return name if len(name) <= MAX_NAME_LENGTH else _fit(name, (parent_name, *path))


def unique_name(segments, taken, identity):
    """`customer__address__city` from its path, made unique within `taken`
    (a dict name → identity) and at most 63 characters. A collision or an
    over-long name gets a short hash of the path, so the same path always gets
    the same suffix."""
    name = SEPARATOR.join(normalize_segment(s) for s in segments)
    if name[0].isdigit():
        name = f"f_{name}"
    if len(name) > MAX_NAME_LENGTH or (name in taken and taken[name] != identity):
        name = _fit(name, identity)
    taken[name] = identity
    return name


# --- schema inference ----------------------------------------------------------


@dataclass
class ColumnSchema:
    name: str
    # Keys from the table's row element to the value; None for a technical
    # column, which is computed rather than read.
    path: tuple
    data_type: str
    nullable: bool
    is_primary_key: bool = False


@dataclass
class TableSchema:
    name: str
    # Keys from the parent's row element to this table's array; () for the root.
    array_path: tuple
    # Keys from the endpoint's record, for display ("lines.taxes").
    json_path: tuple
    columns: list = field(default_factory=list)
    children: list = field(default_factory=list)

    def layout(self):
        """What `ApiTableBinding.layout` stores — all extraction needs."""
        return {
            "array_path": list(self.array_path),
            "columns": {c.name: list(c.path) for c in self.columns if c.path is not None},
        }

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


def _kind(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        if _ISO_DATE.match(value):
            return "date"
        if _ISO_TIMESTAMP.match(value):
            return "timestamp"
        return "str"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        if not value:
            return "empty_array"
        if all(isinstance(v, dict) for v in value):
            return "object_array"
        return "array"
    return "str"


def _scalar_type(kinds):
    if kinds == {"int"}:
        return "bigint"
    if kinds <= {"int", "float"}:
        return "decimal"
    if kinds == {"bool"}:
        return "boolean"
    if kinds == {"date"}:
        return "date"
    if kinds <= {"date", "timestamp"}:
        return "timestamp"
    return "varchar"


def as_record(value):
    """A record that isn't an object (an API returning a list of strings)
    becomes a one-column row."""
    return value if isinstance(value, dict) else {"value": value}


def infer_schema(records, *, name, primary_key=()):
    """The tables a sample of records flattens into. `primary_key` is the
    endpoint's list of dotted field paths."""
    root = _infer_table([as_record(r) for r in records], name=name, array_path=(), json_path=(), level=0)
    pk_paths = {tuple(p.split(".")) for p in primary_key}
    business_key = [c for c in root.columns if c.path in pk_paths]
    for column in business_key:
        column.is_primary_key = True
    if not business_key:
        root.columns[0].is_primary_key = True  # _row_key
    return root


def _infer_table(elements, *, name, array_path, json_path, level):
    kinds, present, arrays, order = {}, {}, {}, []

    def visit(obj, prefix):
        for key, value in obj.items():
            path = prefix + (key,)
            if path not in kinds:
                kinds[path] = set()
                present[path] = 0
                order.append(path)
            kind = _kind(value)
            kinds[path].add(kind)
            if kind != "null":
                present[path] += 1
            if kind == "object" and len(path) < MAX_DEPTH:
                visit(value, path)
            elif kind == "object_array":
                arrays.setdefault(path, []).extend(value)

    for element in elements:
        visit(element, ())

    # Technical columns keep their exact names — a source field can't take
    # them, since a normalized name never starts with "_".
    table = TableSchema(name=name, array_path=array_path, json_path=json_path)
    # A child table's _row_key (<parent key>/<index>) is its key. The root's
    # key is decided by infer_schema, from the endpoint's primary key.
    table.columns.append(ColumnSchema(ROW_KEY, None, "varchar", False, is_primary_key=level > 0))
    if level > 0:
        table.columns.append(ColumnSchema(PARENT_ROW_KEY, None, "varchar", False))
        table.columns.append(ColumnSchema(LIST_INDEX, None, "bigint", False))
    taken = {c.name: ("#", c.name) for c in table.columns}

    decided = set()  # paths turned into a column or a child table: nothing below them counts
    for path in order:
        if any(path[:i] in decided for i in range(1, len(path))):
            continue
        observed = kinds[path] - {"null"}
        nullable = present[path] < len(elements)
        if observed == {"object"} and len(path) < MAX_DEPTH:
            continue  # expanded: its own keys are columns
        decided.add(path)
        if "object_array" in observed and observed <= {"object_array", "empty_array"} and level + 1 < MAX_DEPTH:
            child_name = child_table_name(name, path)
            table.children.append(
                _infer_table(arrays[path], name=child_name, array_path=path, json_path=json_path + path, level=level + 1)
            )
        elif not observed:
            table.columns.append(ColumnSchema(unique_name(path, taken, path), path, "varchar", True))
        elif observed <= _SCALAR_KINDS:
            table.columns.append(ColumnSchema(unique_name(path, taken, path), path, _scalar_type(observed), nullable))
        else:
            table.columns.append(ColumnSchema(unique_name(path, taken, path), path, "json", nullable))
    return table


# --- extraction --------------------------------------------------------------


@dataclass
class LayoutNode:
    """One catalogued table of an endpoint, as extraction needs it — built
    from `ApiTableBinding`s (or from a TableSchema in tests)."""

    id: object
    array_path: tuple
    columns: dict  # name -> path tuple
    children: list = field(default_factory=list)

    @classmethod
    def from_schema(cls, table):
        return cls(
            id=table.name,
            array_path=tuple(table.array_path),
            columns={c.name: tuple(c.path) for c in table.columns if c.path is not None},
            children=[cls.from_schema(child) for child in table.children],
        )

    def ids(self):
        yield self.id
        for child in self.children:
            yield from child.ids()


def get_in(value, path):
    for key in path:
        if isinstance(value, dict) and key in value:
            value = value[key]
        else:
            return None
    return value


def root_row_key(record, primary_key=()):
    """The endpoint's primary key, serialized — or, without one, a stable
    hash of the whole record, so the same record keys the same way on every
    fetch."""
    if primary_key:
        values = [get_in(record, tuple(p.split("."))) for p in primary_key]
        if all(v is not None for v in values):
            return str(values[0]) if len(values) == 1 else json.dumps(values, default=str)
    canonical = json.dumps(record, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


def extract_rows(records, root, *, primary_key=(), wanted=None):
    """{node id: [row dict]} for every table in `wanted` (all by default).
    A child row is keyed `<parent key>/<index>`: unique within its table, and
    the same on every fetch as long as the parent is."""
    wanted = set(root.ids()) if wanted is None else set(wanted)
    rows = {node_id: [] for node_id in wanted}

    def emit(element, node, row_key, parent_key, index):
        if node.id in wanted:
            row = {ROW_KEY: row_key}
            if parent_key is not None:
                row[PARENT_ROW_KEY] = parent_key
                row[LIST_INDEX] = index
            for name, path in node.columns.items():
                row[name] = get_in(element, path)
            rows[node.id].append(row)
        for child in node.children:
            if wanted.isdisjoint(child.ids()):
                continue
            array = get_in(element, child.array_path)
            if isinstance(array, list):
                for i, item in enumerate(array):
                    if isinstance(item, dict):
                        emit(item, child, f"{row_key}/{i}", row_key, i)

    for record in records:
        record = as_record(record)
        emit(record, root, root_row_key(record, primary_key), None, None)
    return rows


def layout_tree(endpoint):
    """The endpoint's catalogued tables as extraction needs them: the root
    binding and its children, from their stored layouts."""
    bindings = list(endpoint.table_bindings.all())
    nodes = {
        b.id: LayoutNode(
            id=b.id,
            array_path=tuple(b.layout.get("array_path", [])),
            columns={name: tuple(path) for name, path in b.layout.get("columns", {}).items()},
        )
        for b in bindings
    }
    root = None
    for binding in bindings:
        if binding.parent_id is None:
            root = nodes[binding.id]
        elif binding.parent_id in nodes:
            nodes[binding.parent_id].children.append(nodes[binding.id])
    if root is None:
        raise ApiRequestError(f"The endpoint '{endpoint.name}' has no root table in the catalog — introspect it again.")
    return root
