"""Live PostgreSQL schema introspection tailored for compact ~3B model prompts."""

from __future__ import annotations

from collections import defaultdict
from typing import Protocol

from sql_agent.models import DateRange, ForeignKeyRelation, QueryResult, SchemaSummary, SchemaTable

_TABLES_AND_COLUMNS_SQL = """
SELECT
    c.relname AS table_name,
    a.attname AS column_name,
    pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
WHERE n.nspname = 'public'
  AND c.relkind IN ('r', 'p')
  AND NOT EXISTS (
      SELECT 1 FROM pg_catalog.pg_inherits i WHERE i.inhrelid = c.oid
  )
  AND a.attnum > 0
  AND NOT a.attisdropped
ORDER BY c.relname, a.attnum
"""

_FOREIGN_KEYS_SQL = """
SELECT
    src.relname AS source_table,
    src_att.attname AS source_column,
    tgt.relname AS target_table,
    tgt_att.attname AS target_column
FROM pg_catalog.pg_constraint con
JOIN pg_catalog.pg_class src ON src.oid = con.conrelid
JOIN pg_catalog.pg_namespace src_ns ON src_ns.oid = src.relnamespace
JOIN pg_catalog.pg_class tgt ON tgt.oid = con.confrelid
JOIN pg_catalog.pg_attribute src_att
    ON src_att.attrelid = con.conrelid AND src_att.attnum = con.conkey[1]
JOIN pg_catalog.pg_attribute tgt_att
    ON tgt_att.attrelid = con.confrelid AND tgt_att.attnum = con.confkey[1]
WHERE con.contype = 'f'
  AND src_ns.nspname = 'public'
  AND NOT EXISTS (
      SELECT 1 FROM pg_catalog.pg_inherits i WHERE i.inhrelid = src.oid
  )
ORDER BY src.relname, src_att.attname
"""

_KNOWN_DATE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("payment", "payment_date"),
    ("rental", "rental_date"),
)


class QueryExecutor(Protocol):
    def execute_readonly(self, sql: str, *, max_rows: int | None = None) -> QueryResult: ...


class SchemaInspector:
    """Introspect base tables, foreign keys, and key date ranges once per session."""

    def __init__(self, executor: QueryExecutor) -> None:
        self._executor = executor

    def introspect(self) -> SchemaSummary:
        tables_result = self._executor.execute_readonly(_TABLES_AND_COLUMNS_SQL, max_rows=500)
        if tables_result.error is not None:
            raise RuntimeError(f"Schema introspection failed: {tables_result.error}")

        grouped_cols: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for row in tables_result.rows:
            table_name, col_name, data_type = str(row[0]), str(row[1]), str(row[2])
            grouped_cols[table_name].append((col_name, data_type))

        tables = tuple(
            SchemaTable(name=table_name, columns=tuple(cols))
            for table_name, cols in sorted(grouped_cols.items())
        )

        fks_result = self._executor.execute_readonly(_FOREIGN_KEYS_SQL, max_rows=500)
        foreign_keys: list[ForeignKeyRelation] = []
        if fks_result.error is None:
            for row in fks_result.rows:
                foreign_keys.append(
                    ForeignKeyRelation(
                        source_table=str(row[0]),
                        source_column=str(row[1]),
                        target_table=str(row[2]),
                        target_column=str(row[3]),
                    )
                )

        date_ranges: list[DateRange] = []
        table_columns = {t.name: {col for col, _ in t.columns} for t in tables}
        for table_name, column_name in _KNOWN_DATE_COLUMNS:
            if column_name not in table_columns.get(table_name, set()):
                continue
            range_sql = (
                f"SELECT MIN({column_name})::date::text AS min_val, "
                f"MAX({column_name})::date::text AS max_val "
                f"FROM public.{table_name}"
            )
            range_res = self._executor.execute_readonly(range_sql, max_rows=1)
            if range_res.error is None and range_res.rows:
                min_val, max_val = range_res.rows[0]
                date_ranges.append(
                    DateRange(
                        table=table_name,
                        column=column_name,
                        min_value=str(min_val) if min_val is not None else None,
                        max_value=str(max_val) if max_val is not None else None,
                    )
                )

        return SchemaSummary(
            tables=tables,
            foreign_keys=tuple(foreign_keys),
            date_ranges=tuple(date_ranges),
        )
