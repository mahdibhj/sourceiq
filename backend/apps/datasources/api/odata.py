"""OData `$metadata` → tables (API_DATASOURCES.md).

For OData the schema is declared, not inferred: introspection translates the
entity type behind an endpoint into the same `TableSchema` the REST inference
produces — same naming, same technical columns, same child tables — so the
preview's extraction (`flatten.extract_rows`) can't tell the two apart. No
record is read.

`$metadata` is a third party's XML, so it is parsed with defusedxml: no entity
of it can reach outside the document or expand without bound.
"""

from dataclasses import dataclass, field

from defusedxml import ElementTree as SafeElementTree

from .flatten import (
    LIST_INDEX,
    MAX_DEPTH,
    PARENT_ROW_KEY,
    ROW_KEY,
    ColumnSchema,
    TableSchema,
    child_table_name,
    unique_name,
)
from .http import ApiRequestError

# §7.2's mapping. Types absent from both maps (an enum, a type definition)
# fall back to varchar.
EDM_TYPES = {
    "Edm.String": "varchar",
    "Edm.Guid": "uuid",
    "Edm.Int16": "bigint",
    "Edm.Int32": "bigint",
    "Edm.Int64": "bigint",
    "Edm.Byte": "bigint",
    "Edm.SByte": "bigint",
    "Edm.Decimal": "decimal",
    "Edm.Double": "decimal",
    "Edm.Single": "decimal",
    "Edm.Boolean": "boolean",
    "Edm.Date": "date",
    "Edm.DateTimeOffset": "timestamp",
    "Edm.DateTime": "timestamp",
    "Edm.TimeOfDay": "time",
    "Edm.Time": "time",
}
# No column at all: binary payloads and spatial values have nothing a table
# column could usefully hold.
_SKIPPED_PREFIXES = ("Edm.Binary", "Edm.Stream", "Edm.Geography", "Edm.Geometry")


@dataclass
class EdmProperty:
    name: str
    type: str
    nullable: bool


@dataclass
class EdmType:
    name: str
    base: str = ""
    key: list = field(default_factory=list)
    properties: list = field(default_factory=list)


@dataclass
class EdmRelation:
    """A declared foreign key: `dependent_type.dependent_props` reference
    `principal_type.principal_props`."""

    dependent_type: str
    dependent_props: list
    principal_type: str
    principal_props: list


@dataclass
class EdmMetadata:
    entity_types: dict
    complex_types: dict
    entity_sets: dict  # set name -> qualified entity type
    container_name: str
    relations: list

    def resolve(self, qualified, table):
        """Own properties plus inherited ones, base first; the key from the
        nearest type that declares one."""
        chain, current = [], table.get(qualified)
        while current is not None and len(chain) < 16:
            chain.append(current)
            current = table.get(current.base) if current.base else None
        properties = [p for t in reversed(chain) for p in t.properties]
        key = next((t.key for t in chain if t.key), [])
        return properties, key


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _children(element, name):
    return [child for child in element if _local(child.tag) == name]


def _unwrap(type_name):
    if type_name.startswith("Collection(") and type_name.endswith(")"):
        return type_name[len("Collection("):-1], True
    return type_name, False


def parse_metadata(text):
    try:
        root = SafeElementTree.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except Exception as exc:  # noqa: BLE001 — ParseError or a defusedxml refusal: either way, unusable
        raise ApiRequestError("The API's $metadata isn't a readable EDMX document.") from exc

    schemas = [element for element in root.iter() if _local(element.tag) == "Schema"]
    aliases = {s.get("Alias"): s.get("Namespace") for s in schemas if s.get("Alias")}

    def qualify(name):
        if not name:
            return ""
        inner, is_collection = _unwrap(name)
        if "." in inner and not inner.startswith("Edm."):
            prefix, local = inner.rsplit(".", 1)
            inner = f"{aliases.get(prefix, prefix)}.{local}"
        return f"Collection({inner})" if is_collection else inner

    entity_types, complex_types, entity_sets, relations = {}, {}, {}, []
    container_name = ""

    def read_type(element, namespace):
        return EdmType(
            name=f"{namespace}.{element.get('Name')}",
            base=qualify(element.get("BaseType")),
            key=[ref.get("Name") for key in _children(element, "Key") for ref in _children(key, "PropertyRef")],
            properties=[
                EdmProperty(p.get("Name"), qualify(p.get("Type") or "Edm.String"), p.get("Nullable", "true") != "false")
                for p in _children(element, "Property")
            ],
        )

    for schema in schemas:
        namespace = schema.get("Namespace")
        for element in _children(schema, "EntityType"):
            edm_type = read_type(element, namespace)
            entity_types[edm_type.name] = edm_type
            # v4: the foreign key sits on the navigation property itself.
            for navigation in _children(element, "NavigationProperty"):
                constraints = _children(navigation, "ReferentialConstraint")
                if constraints:
                    target, _ = _unwrap(qualify(navigation.get("Type")))
                    relations.append(
                        EdmRelation(
                            edm_type.name,
                            [c.get("Property") for c in constraints],
                            target,
                            [c.get("ReferencedProperty") for c in constraints],
                        )
                    )
        for element in _children(schema, "ComplexType"):
            edm_type = read_type(element, namespace)
            complex_types[edm_type.name] = edm_type
        # v2: the foreign key sits on an Association, between two roles.
        for association in _children(schema, "Association"):
            ends = {end.get("Role"): qualify(end.get("Type")) for end in _children(association, "End")}
            for constraint in _children(association, "ReferentialConstraint"):
                principal = next(iter(_children(constraint, "Principal")), None)
                dependent = next(iter(_children(constraint, "Dependent")), None)
                if principal is None or dependent is None:
                    continue
                relations.append(
                    EdmRelation(
                        ends.get(dependent.get("Role"), ""),
                        [r.get("Name") for r in _children(dependent, "PropertyRef")],
                        ends.get(principal.get("Role"), ""),
                        [r.get("Name") for r in _children(principal, "PropertyRef")],
                    )
                )
        for container in _children(schema, "EntityContainer"):
            if not container_name or container.get("IsDefaultEntityContainer") == "true":
                container_name = container.get("Name") or ""
            for entity_set in _children(container, "EntitySet"):
                entity_sets[entity_set.get("Name")] = qualify(entity_set.get("EntityType"))

    if not entity_types:
        raise ApiRequestError("The API's $metadata declares no entity type.")
    return EdmMetadata(entity_types, complex_types, entity_sets, container_name, relations)


def entity_type_for(metadata, endpoint):
    """The endpoint's entity type: the one discovery stored, else the entity
    set its path names."""
    if endpoint.odata_entity_type and endpoint.odata_entity_type in metadata.entity_types:
        return endpoint.odata_entity_type
    set_name = endpoint.path.strip("/").split("?")[0]
    qualified = metadata.entity_sets.get(set_name)
    if not qualified or qualified not in metadata.entity_types:
        raise ApiRequestError(f"'{set_name}' isn't an entity set of this OData service.")
    return qualified


def table_schema(metadata, entity_type, *, name):
    """The TableSchema of one entity type — columns from its properties,
    complex properties flattened, collections of complex values as child
    tables, all under flatten's depth limit and naming rules."""
    properties, key = metadata.resolve(entity_type, metadata.entity_types)
    table = _table(metadata, properties, name=name, array_path=(), json_path=(), level=0)
    key_paths = {(k,) for k in key}
    keyed = [c for c in table.columns if c.path in key_paths]
    for column in keyed:
        column.is_primary_key = True
    if not keyed:
        table.columns[0].is_primary_key = True
    return table, key


def _table(metadata, properties, *, name, array_path, json_path, level):
    table = TableSchema(name=name, array_path=array_path, json_path=json_path)
    table.columns.append(ColumnSchema(ROW_KEY, None, "varchar", False, is_primary_key=level > 0))
    if level > 0:
        table.columns.append(ColumnSchema(PARENT_ROW_KEY, None, "varchar", False))
        table.columns.append(ColumnSchema(LIST_INDEX, None, "bigint", False))
    taken = {c.name: ("#", c.name) for c in table.columns}

    def column(path, data_type, nullable):
        table.columns.append(ColumnSchema(unique_name(path, taken, path), path, data_type, nullable))

    def add(props, prefix):
        for prop in props:
            path = prefix + (prop.name,)
            base, is_collection = _unwrap(prop.type)
            if base.startswith(_SKIPPED_PREFIXES):
                continue
            if base in metadata.complex_types:
                inner, _ = metadata.resolve(base, metadata.complex_types)
                if not is_collection and len(path) < MAX_DEPTH:
                    add(inner, path)
                elif is_collection and level + 1 < MAX_DEPTH:
                    table.children.append(
                        _table(
                            metadata, inner, name=child_table_name(name, path), array_path=path,
                            json_path=json_path + path, level=level + 1,
                        )
                    )
                else:
                    column(path, "json", True)
            elif is_collection:
                column(path, "json", True)
            else:
                column(path, EDM_TYPES.get(base, "varchar"), prop.nullable)

    add(properties, ())
    return table
