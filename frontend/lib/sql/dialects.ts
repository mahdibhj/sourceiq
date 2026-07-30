import { MSSQL, MySQL, PostgreSQL, StandardSQL, type SQLDialect } from "@codemirror/lang-sql";
import type { SqlLanguage } from "sql-formatter";

/** Maps a QueryExec's real `dialect_code` (== the datasource's db_type.code)
 * to CodeMirror's matching built-in SQL dialect, so keywords/quoting reflect
 * what the datasource actually speaks — falls back to a neutral dialect (no
 * vendor-specific keyword set) for anything else. */
export function codeMirrorDialectFor(dialectCode: string): SQLDialect {
  switch (dialectCode) {
    case "mssql":
      return MSSQL;
    case "postgresql":
      return PostgreSQL;
    // An API datasource's queries run on DuckDB (API_DATASOURCES.md),
    // whose syntax and quoting follow PostgreSQL's closely enough to highlight.
    case "duckdb":
      return PostgreSQL;
    case "mysql":
      return MySQL;
    default:
      return StandardSQL;
  }
}

/** Same mapping for sql-formatter's "Format SQL" button. */
export function formatterLanguageFor(dialectCode: string): SqlLanguage {
  switch (dialectCode) {
    case "mssql":
      return "tsql";
    case "postgresql":
      return "postgresql";
    case "duckdb":
      return "duckdb";
    case "mysql":
      return "mysql";
    default:
      return "sql";
  }
}
