import { JsonPageSection, JsonTable } from "@/components/ui/json-table";
import { getCatalogDataExport } from "@/lib/actions/catalog";
import { catalogFilterFieldGroup, filterCatalogRecordsById } from "@/lib/utils/catalogFilter";
import type { CatalogDataExport } from "@/types/catalog";

const GROUP_TITLES: Record<keyof CatalogDataExport, string> = {
  datasource: "Data Source",
  tables: "Tables Catalog",
  columns: "Columns Catalog",
  relations: "Relations Catalog",
};

// "See all data" — a deliberately bare page, not
// nested under (app)'s layout (no sidebar/header). Rendered as a modern
// table per group, not a raw JSON dump — see
// components/ui/json-table.tsx. Opened in a new tab from Agents Workspace's
// execution view for a Catalog Data node, scoped to exactly that node's
// configured groups
// (?datasource={id}&groups=ds,tables,columns,relations). Still behind the
// same auth middleware as every other route (not a public path), since the
// underlying data is project-scoped.
//
// Filter-aware — it doesn't dump the whole export when the Catalog Data node
// it was opened from has a Filter enabled. The execution view appends filterField/filterOperator/
// filterIds when it has a resolved comparison array (same one its own
// inline "Filtered results" section already computes); when present, only
// the one group that field belongs to (catalogFilterFieldGroup) is narrowed
// down via filterCatalogRecordsById — the exact same match logic, extracted
// into lib/utils/catalogFilter.ts so this Server Component and that
// "use client" view can both call it. Other requested groups on the same
// node (if any) are returned unfiltered, same as the inline section's own
// "only this one group is what Filter was configured against" posture. A
// missing/invalid filterField, or one that resolves to "ds" (filters by
// name, not id — never filterable this way), is simply ignored — the plain
// unfiltered export is returned, same as opening the link with no filter
// params at all.
export default async function CatalogDataPage({
  searchParams,
}: {
  searchParams: Promise<{ datasource?: string; groups?: string; filterField?: string; filterOperator?: string; filterIds?: string }>;
}) {
  const { datasource, groups, filterField, filterOperator, filterIds } = await searchParams;
  const datasourceId = Number(datasource);
  const groupList = (groups ?? "").split(",").filter(Boolean);

  if (!datasourceId || groupList.length === 0) {
    return (
      <main className="mx-auto max-w-5xl p-6">
        <p className="text-sm text-error">datasource and groups query params are required.</p>
      </main>
    );
  }

  const result = await getCatalogDataExport(datasourceId, groupList);
  if (!result.ok) {
    return (
      <main className="mx-auto max-w-5xl p-6">
        <p className="text-sm text-error">{result.error}</p>
      </main>
    );
  }

  let data: CatalogDataExport = result.data;
  if (filterField && (filterOperator === "in" || filterOperator === "not_in") && filterIds) {
    const filterGroup = catalogFilterFieldGroup(filterField);
    if (filterGroup && filterGroup !== "ds" && Array.isArray(data[filterGroup])) {
      const comparisonArray = filterIds.split(",").filter(Boolean);
      data = {
        ...data,
        [filterGroup]: filterCatalogRecordsById(data[filterGroup] as { id: number }[], comparisonArray, filterOperator, filterField),
      };
    }
  }

  const groupEntries = (Object.keys(GROUP_TITLES) as (keyof CatalogDataExport)[]).filter((group) => data[group] !== undefined);

  return (
    <main className="mx-auto max-w-5xl space-y-6 p-6">
      <h1 className="text-lg font-semibold text-foreground">Catalog Data</h1>
      {groupEntries.map((group) => (
        <JsonPageSection key={group} title={GROUP_TITLES[group]}>
          <JsonTable data={data[group]} />
        </JsonPageSection>
      ))}
    </main>
  );
}
