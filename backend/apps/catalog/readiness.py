def _relations_for_table(ds_table):
    from .models import TableRelation

    column_ids = ds_table.columns.values_list("id", flat=True)
    return TableRelation.objects.filter(from_column_id__in=column_ids) | TableRelation.objects.filter(
        to_column_id__in=column_ids
    )


def compute_checks(ds_table):
    """Returns the readiness checks from DATASOURCE_DOCUMENTATION.md, plus whether any
    documentation effort has started at all (used to distinguish not_started from draft).

    Note: the "measure identified" check was dropped when column_role was removed from
    DsColumn — there's no longer a deterministic field to base it on."""
    columns = list(ds_table.columns.all()) if ds_table.pk else []

    has_grain = bool(ds_table.grain)
    has_business_key = any(c.is_primary_key for c in columns)

    relations = _relations_for_table(ds_table) if ds_table.pk else []
    relations_acknowledged = all(
        r.is_validated or r.relationship_role == r.RelationshipRole.UNKNOWN for r in relations
    )

    any_progress = (
        bool(ds_table.grain)
        or bool(ds_table.ai_description)
        or ds_table.table_role != ds_table.TableRole.UNKNOWN
    )

    return {
        "has_grain": has_grain,
        "has_business_key": has_business_key,
        "relations_acknowledged": relations_acknowledged,
        "_any_progress": any_progress,
    }


def compute_readiness(ds_table):
    """Returns the DsTable.DocumentationStatus value: not_started / draft / ready."""
    checks = compute_checks(ds_table)
    core_checks = {k: v for k, v in checks.items() if not k.startswith("_")}

    if all(core_checks.values()):
        return ds_table.DocumentationStatus.READY
    if checks["_any_progress"]:
        return ds_table.DocumentationStatus.DRAFT
    return ds_table.DocumentationStatus.NOT_STARTED
