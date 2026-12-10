import pytest

from sql_agent.validation import validate_readonly_sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        (
            "SELECT c.name, SUM(p.amount) AS revenue "
            "FROM category c "
            "JOIN film_category fc ON c.category_id = fc.category_id "
            "JOIN inventory i ON fc.film_id = i.film_id "
            "JOIN rental r ON i.inventory_id = r.inventory_id "
            "JOIN payment p ON r.rental_id = p.rental_id "
            "WHERE p.payment_date >= '2025-01-01' AND p.payment_date < '2026-01-01' "
            "GROUP BY c.name ORDER BY revenue DESC"
        ),
        "WITH top_films AS (SELECT film_id, title FROM film LIMIT 10) SELECT * FROM top_films",
        (
            "SELECT title FROM film WHERE rating = 'PG' "
            "UNION ALL SELECT title FROM film WHERE rating = 'G'"
        ),
        "SELECT COUNT(*) FROM rental;",
    ],
)
def test_valid_readonly_queries_are_accepted(sql: str) -> None:
    result = validate_readonly_sql(sql, max_rows=100)
    assert result.valid is True
    assert result.normalized_sql is not None
    assert result.error is None


@pytest.mark.parametrize(
    ("sql", "reason_hint"),
    [
        ("", "empty"),
        ("   -- just a comment", "empty"),
        ("DELETE FROM payment WHERE payment_id = 1", "read-only"),
        ("UPDATE film SET rental_rate = 0.99", "read-only"),
        ("INSERT INTO actor (first_name, last_name) VALUES ('A', 'B')", "read-only"),
        ("DROP TABLE film", "read-only"),
        ("TRUNCATE TABLE rental", "read-only"),
        ("ALTER TABLE film ADD COLUMN x int", "read-only"),
        ("CREATE TABLE evil (id int)", "read-only"),
        ("SELECT 1; DROP TABLE film;", "single"),
        ("WITH deleted AS (DELETE FROM payment RETURNING *) SELECT * FROM deleted", "forbidden"),
        ("SELECT * INTO temp_films FROM film", "forbidden"),
        ("SELECT * FROM film FOR UPDATE", "locking"),
        ("SELECT pg_sleep(10)", "function"),
        ("SELECT pg_read_file('/etc/passwd')", "function"),
        ("COPY film TO '/tmp/films.csv'", "read-only"),
        ("GRANT ALL ON TABLE film TO public", "read-only"),
        ("DO $$ BEGIN PERFORM 1; END $$;", "read-only"),
        ("SELECT FROM WHERE", "parse"),
    ],
)
def test_unsafe_or_invalid_sql_is_rejected(sql: str, reason_hint: str) -> None:
    result = validate_readonly_sql(sql, max_rows=100)
    assert result.valid is False
    assert result.normalized_sql is None
    assert result.error is not None
    assert reason_hint in result.error.lower()


def test_preserves_small_limit_and_caps_unbounded_or_huge_limit() -> None:
    small = validate_readonly_sql("SELECT title FROM film ORDER BY title LIMIT 5", max_rows=50)
    assert small.valid is True
    assert small.normalized_sql is not None
    assert "LIMIT 5" in small.normalized_sql

    unbounded = validate_readonly_sql("SELECT title FROM film", max_rows=50)
    assert unbounded.valid is True
    assert unbounded.normalized_sql is not None
    assert "LIMIT 51" in unbounded.normalized_sql

    huge = validate_readonly_sql("SELECT title FROM film LIMIT 99999", max_rows=50)
    assert huge.valid is True
    assert huge.normalized_sql is not None
    assert "LIMIT 51" in huge.normalized_sql
