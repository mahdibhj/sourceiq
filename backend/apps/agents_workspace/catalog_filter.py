"""Catalog Data's "Filter" comparison/matching logic, in Python so the
agent engine can apply it to the *real* prompt a Get Answer node sends to the
LLM, not just the Executor's own read-only preview. Mirrors
`frontend/lib/utils/catalogFilter.ts` field-for-field/case-for-case — keep
the two in sync if either changes."""

CATALOG_FILTER_FIELDS_BY_GROUP = {
    "ds": ["ds_name", "ds_database_name"],
    "tables": ["table_id"],
    "columns": ["column_id", "column_parent_table_id"],
    "relations": ["relation_id", "relation_from_table_id", "relation_to_table_id", "relation_from_or_to_table_id"],
}

_GROUP_BY_FIELD = {field: group for group, fields in CATALOG_FILTER_FIELDS_BY_GROUP.items() for field in fields}


def catalog_filter_field_group(field_key):
    """Which Catalog Data Group a Filter field key belongs to — the inverse
    of CATALOG_FILTER_FIELDS_BY_GROUP."""
    return _GROUP_BY_FIELD.get(field_key)


def _catalog_filter_compare_values(field_key, record):
    """Which id(s) on a real catalog record a given Filter field key actually
    compares — mirrors catalogFilterCompareValues in catalogFilter.ts."""
    if field_key == "column_parent_table_id":
        return [record.get("ds_table")]
    if field_key == "relation_from_table_id":
        return [record.get("from_table_id")]
    if field_key == "relation_to_table_id":
        return [record.get("to_table_id")]
    if field_key == "relation_from_or_to_table_id":
        return [record.get("from_table_id"), record.get("to_table_id")]
    return [record.get("id")]


def filter_catalog_records_by_id(records, comparison_array, operator, field_key):
    """The real catalog records whose id(s) at `field_key`
    (_catalog_filter_compare_values) are in/not in the Filter's comparison
    array — string-compared so a numeric id and its JSON/string equivalent
    both match regardless of which type the source data happens to use."""
    id_set = {str(v) for v in comparison_array}

    def matches(record):
        is_in = any(str(v) in id_set for v in _catalog_filter_compare_values(field_key, record))
        return is_in if operator == "in" else not is_in

    return [r for r in records if matches(r)]
