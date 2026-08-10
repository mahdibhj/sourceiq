"""Project & sources blocks: project_overview, datasource_overview (spec §3).

Field allow-lists are explicit — never ``model_to_dict`` — so a secret
(``DataSource.password_encrypted``) can never leak into a snapshot (spec §10 #5).
"""

from .registry import register


@register("project_overview")
def project_overview(section, ctx):
    project = ctx.project
    members = [
        {
            "name": role.user.get_full_name() or role.user.get_username(),
            "role": role.get_role_display(),
        }
        for role in project.member_roles.select_related("user").all()
    ]
    return {
        "data": {
            "name": project.name,
            "description": project.description,
            "organization": project.organization.name,
            "status": project.get_status_display(),
            "created_at": project.created_at.isoformat() if project.created_at else None,
            "members": members,
        }
    }


@register("datasource_overview")
def datasource_overview(section, ctx):
    ds_ids = ctx.scope(section, "datasource_ids")
    datasources = ctx.project.datasources.select_related("db_type").all()
    if ds_ids:
        datasources = datasources.filter(id__in=ds_ids)

    rows = []
    for datasource in datasources:
        rows.append(
            {
                # Allow-list only — host/database are shown, credentials
                # (username/password_encrypted) are never serialized.
                "name": datasource.name,
                "db_type": datasource.db_type.name,
                "host": datasource.host,
                "database": datasource.database_name,
                "schema": datasource.schema_name or "",
                "connection_status": datasource.get_connection_status_display(),
                "table_count": datasource.tables.count(),
                "last_sync_at": datasource.last_sync_at.isoformat() if datasource.last_sync_at else None,
                "description": datasource.description or datasource.ai_description,
            }
        )
    return {"data": {"datasources": rows}, "status": "ok" if rows else "empty"}
