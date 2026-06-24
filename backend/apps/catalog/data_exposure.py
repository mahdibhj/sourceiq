"""The one place that decides which of a client's real values may reach an LLM.

`DataSource.llm_data_exposure` is a promise made to a client ("no row of ours
leaves"). A promise enforced by remembering to filter a string in three prompt
templates is not a promise, so this module filters the **data structures**
instead: `narration.py` builds its prompts exclusively from what a `Policy`
returns, and therefore cannot include what the policy removed — there is no
string left to forget.

Why only this module needs to exist: the Schema Narrator is the sole agent
that ever puts values in a prompt. The Relationship Interpreter, SQL Dev
agent, Lineage Mapper and KPI Extractor all work from
names, types, keys and counts, at every level (`DATA_FLOW.md`). Client
*documents* — which the user uploaded precisely so they would be read — are a
separate flow, out of this policy's scope and documented as such.

Performance: a policy is resolved once per prompt build, from the datasource
already loaded on the table, and every method after that is dictionary work on
JSON already in memory. Filtering costs no query, and `metadata_only` costs
strictly fewer (profiling stops issuing the sample-row and distinct-value
passes entirely).
"""

from apps.datasources.models import DataExposure

# Column statistics that carry an actual value from the client's data, as
# opposed to a count *about* it. `min`/`max` are values in the plainest sense —
# the oldest date, the largest amount — and `distinct_values` is a literal list
# of them. `null_count`/`distinct_count` are measurements, and stay at every
# level, because a count reveals shape without revealing content.
VALUE_BEARING_STATS = ("distinct_values", "min", "max")


class Policy:
    """Resolved once per prompt build; every method is pure."""

    __slots__ = ("level",)

    def __init__(self, level):
        self.level = level

    # --- what may be read from the client's database -----------------------

    @property
    def collects_values(self):
        """False when profiling must not even *read* sample rows or distinct
        values — the strongest form of the promise, and the cheapest to keep."""
        return self.level != DataExposure.METADATA_ONLY

    # --- what may be put in a prompt ---------------------------------------

    @property
    def sends_sample_rows(self):
        return self.level == DataExposure.FULL

    @property
    def sends_values(self):
        return self.level != DataExposure.METADATA_ONLY

    def sample_rows(self, ds_table, limit):
        """The sample rows this policy allows in a prompt — always a list, so
        callers never branch on None."""
        if not self.sends_sample_rows:
            return []
        return ((ds_table.profiling_data or {}).get("sample_rows") or [])[:limit]

    def column_stats(self, column):
        """A filtered copy of the column's profiling stats. A copy, not the
        stored dict: nothing here may mutate what profiling wrote."""
        stats = column.profiling_stats or {}
        if self.sends_values:
            return dict(stats)
        return {key: value for key, value in stats.items() if key not in VALUE_BEARING_STATS}


def policy_for_datasource(datasource):
    return Policy(datasource.llm_data_exposure)


def policy_for_table(ds_table):
    """Resolves the policy from the table's datasource.

    Callers that narrate in bulk should `select_related("datasource")` — the
    attribute access below is what would otherwise become one query per table.
    """
    return policy_for_datasource(ds_table.datasource)


def purge_stored_values(datasource):
    """Drops every stored value for a datasource, so that switching to
    `metadata_only` is retroactive rather than merely prospective.

    The prompt-side filter already guarantees nothing leaves at that level;
    this is about the second question a security review asks, which is not
    "what do you send" but "what do you still hold". Returns
    `(tables_cleared, columns_cleared)` so the API can say what it did.

    Rows are selected by `has_any_keys` so a second switch to the same level is
    a no-op instead of a full rewrite of the catalogue.
    """
    from .models import DsColumn, DsTable

    tables = DsTable.objects.filter(datasource=datasource, profiling_data__has_key="sample_rows")
    tables_cleared = tables.update(profiling_data={})

    columns = DsColumn.objects.filter(
        ds_table__datasource=datasource,
        profiling_stats__has_any_keys=list(VALUE_BEARING_STATS),
    ).only("id", "profiling_stats")

    to_update = []
    for column in columns.iterator(chunk_size=2000):
        column.profiling_stats = {
            key: value for key, value in (column.profiling_stats or {}).items() if key not in VALUE_BEARING_STATS
        }
        to_update.append(column)
    DsColumn.objects.bulk_update(to_update, ["profiling_stats"], batch_size=1000)

    return tables_cleared, len(to_update)
