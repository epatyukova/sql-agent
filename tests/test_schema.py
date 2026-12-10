from sql_agent.models import QueryResult
from sql_agent.schema import SchemaInspector


class _FakeExecutor:
    def __init__(self, responses: list[QueryResult]) -> None:
        self._responses = list(responses)
        self.queries: list[str] = []

    def execute_readonly(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
        self.queries.append(sql)
        return self._responses.pop(0)


def test_schema_inspector_builds_compact_prompt_with_fks_and_dates() -> None:
    executor = _FakeExecutor(
        [
            QueryResult(
                columns=("table_name", "column_name", "data_type"),
                rows=(
                    ("category", "category_id", "integer"),
                    ("category", "name", "text"),
                    ("film_category", "film_id", "integer"),
                    ("film_category", "category_id", "integer"),
                    ("payment", "payment_id", "integer"),
                    ("payment", "amount", "numeric"),
                    ("payment", "payment_date", "timestamp with time zone"),
                    ("rental", "rental_id", "integer"),
                    ("rental", "rental_date", "timestamp with time zone"),
                ),
                row_count=9,
            ),
            QueryResult(
                columns=("source_table", "source_column", "target_table", "target_column"),
                rows=(("film_category", "category_id", "category", "category_id"),),
                row_count=1,
            ),
            QueryResult(
                columns=("min_val", "max_val"),
                rows=(("2022-01-01", "2026-02-28"),),
                row_count=1,
            ),
            QueryResult(
                columns=("min_val", "max_val"),
                rows=(("2022-01-01", "2026-02-28"),),
                row_count=1,
            ),
        ]
    )

    summary = SchemaInspector(executor).introspect()

    assert [table.name for table in summary.tables] == [
        "category",
        "film_category",
        "payment",
        "rental",
    ]
    assert len(summary.foreign_keys) == 1
    assert len(summary.date_ranges) == 2

    prompt_text = summary.to_prompt_text()
    assert "category: category_id (integer), name (text)" in prompt_text
    assert "film_category.category_id -> category.category_id" in prompt_text
    assert "payment.payment_date: 2022-01-01 to 2026-02-28" in prompt_text
