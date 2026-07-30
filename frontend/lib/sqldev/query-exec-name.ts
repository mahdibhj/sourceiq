/** A worksheet's display name — "Query 3", where 3 is its position among its
 * datasource's worksheets (SQL_DEV.md §17). One helper so the tree, the tab
 * bar and the worksheet header can't drift apart on how a worksheet is named,
 * and the same wording the backend uses ("Query n": lineage, documentation).
 *
 * `table_seq` is server-assigned and stable; the fallback covers the moment
 * before a worksheet's detail has loaded, where all we have is its id.
 */
export function queryExecName(queryExec: { table_seq?: number } | null | undefined, id?: number): string {
  if (queryExec?.table_seq) return `Query ${queryExec.table_seq}`;
  return id === undefined ? "Query" : `Query #${id}`;
}

/** "Query 3 - Sales DB" — the name plus the datasource it counts within, for
 * the places that show a worksheet outside its datasource group in the tree
 * and so have no header above them saying which datasource the number belongs
 * to.
 */
export function queryExecNameWithDatasource(
  queryExec: { table_seq?: number; datasource_name?: string } | null | undefined,
  id?: number
): string {
  const name = queryExecName(queryExec, id);
  return queryExec?.datasource_name ? `${name} - ${queryExec.datasource_name}` : name;
}
